"""Build the CMDB inventory from the Home Assistant registries."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .adapters import NetworkSnapshot
from .const import (
    CLASS_APPLICATION,
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_NETWORK_DEVICE,
    CLASS_SERVICE,
    CLASS_UNKNOWN,
    CONF_EXCLUDED_INTEGRATIONS,
    DOMAIN,
    HASSIO_SPECIAL,
    INTEGRATION_CLASS_MAP,
    REL_CONNECTED_TO,
    SAVE_DELAY,
    SOURCE_HA,
    SOURCE_MANUAL,
    SOURCE_ROUTER,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .models import ConfigurationItem, Interface, Relationship

_LOGGER = logging.getLogger(__name__)

SIGNAL_INVENTORY_UPDATED = f"{DOMAIN}_inventory_updated"

# Fields a user may override manually; HA never overwrites these.
OVERRIDABLE_FIELDS = frozenset(
    {
        "name",
        "ci_class",
        "manufacturer",
        "model",
        "firmware",
        "hardware_version",
        "serial_number",
        "area",
        "configuration_url",
    }
)

_CONNECTION_KINDS = {
    dr.CONNECTION_NETWORK_MAC: "mac",
    dr.CONNECTION_ZIGBEE: "zigbee",
    dr.CONNECTION_BLUETOOTH: "bluetooth",
    dr.CONNECTION_UPNP: "upnp",
}


def classify(
    domains: list[str],
    entry_type: dr.DeviceEntryType | None,
    identifiers: set[tuple[str, str]],
    entity_domains: set[str],
) -> str:
    """Derive a CI class from what HA knows about a device."""
    for ident_domain, ident in identifiers:
        if ident_domain == "hassio":
            # Supervisor devices: Core, Supervisor, OS, host, or an app.
            return HASSIO_SPECIAL.get(ident, CLASS_APPLICATION)
    if entry_type is dr.DeviceEntryType.SERVICE:
        return CLASS_SERVICE
    for domain in domains:
        if domain in INTEGRATION_CLASS_MAP:
            return INTEGRATION_CLASS_MAP[domain]
    if "media_player" in entity_domains:
        return CLASS_MEDIA_DEVICE
    if entity_domains & {"light", "switch", "cover", "climate", "lock", "fan"}:
        return CLASS_IOT_DEVICE
    if "device_tracker" in entity_domains and "sensor" in entity_domains:
        return CLASS_CLIENT
    return CLASS_HARDWARE


def capabilities(entries: list[er.RegistryEntry]) -> list[str]:
    """Derive what can be done with a device from its entities."""
    caps: set[str] = set()
    for entry in entries:
        device_class = entry.device_class or entry.original_device_class
        if entry.domain == "update":
            caps.add("firmware_update")
        elif entry.domain == "button" and device_class == "restart":
            caps.add("restart")
        elif entry.domain == "device_tracker":
            caps.add("presence")
        elif entry.domain == "sensor" and device_class == "battery":
            caps.add("battery")
        elif entry.domain == "camera":
            caps.add("camera")
    return sorted(caps)


class InventoryManager:
    """Keeps the CI inventory in sync with the HA registries."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the manager."""
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # Persistent per-CI data: ci_id, first_seen, manual overrides.
        self._records: dict[str, dict[str, Any]] = {}
        self.cis: dict[str, ConfigurationItem] = {}
        self.relationships: list[Relationship] = []
        # Latest snapshot from the router adapter, if one is configured.
        self.network: NetworkSnapshot | None = None
        self._dirty = False
        self.router: Any = None  # RouterCoordinator when a router is set up
        self._unsubs: list[Callable[[], None]] = []
        self._debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=2,
            immediate=False,
            function=self._async_rebuild_and_notify,
        )

    async def async_setup(self) -> None:
        """Load stored data, build the inventory and start listening."""
        stored = await self._store.async_load()
        self._records = (stored or {}).get("records", {})
        self.async_rebuild()
        for event in (
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            ar.EVENT_AREA_REGISTRY_UPDATED,
            fr.EVENT_FLOOR_REGISTRY_UPDATED,
            lr.EVENT_LABEL_REGISTRY_UPDATED,
        ):
            self._unsubs.append(self.hass.bus.async_listen(event, self._on_change))

    @callback
    def async_shutdown(self) -> None:
        """Stop listening and flush pending writes."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._debouncer.async_cancel()

    @callback
    def _on_change(self, _event: Event) -> None:
        self._debouncer.async_schedule_call()

    async def _async_rebuild_and_notify(self) -> None:
        self.async_rebuild()
        async_dispatcher_send(self.hass, SIGNAL_INVENTORY_UPDATED)

    @callback
    def async_set_network(self, snapshot: NetworkSnapshot | None) -> None:
        """Merge a new router snapshot into the inventory."""
        self.network = snapshot
        self.async_rebuild()
        async_dispatcher_send(self.hass, SIGNAL_INVENTORY_UPDATED)

    @property
    def excluded_integrations(self) -> set[str]:
        """Integrations the user chose not to include."""
        return set(self.entry.options.get(CONF_EXCLUDED_INTEGRATIONS, []))

    @callback
    def async_set_override(self, ci_id: str, field: str, value: Any) -> None:
        """Set (or clear with None) a manual value for a CI field."""
        if field not in OVERRIDABLE_FIELDS:
            raise ValueError(f"Field {field} cannot be overridden")
        record = self._records[ci_id]
        overrides = record.setdefault("overrides", {})
        if value is None:
            overrides.pop(field, None)
        else:
            overrides[field] = value
        self._dirty = True
        self.async_rebuild()

    @callback
    def async_rebuild(self) -> None:
        """Rebuild all CIs from the registries."""
        dev_reg = dr.async_get(self.hass)
        ent_reg = er.async_get(self.hass)
        area_reg = ar.async_get(self.hass)
        floor_reg = fr.async_get(self.hass)
        label_reg = lr.async_get(self.hass)
        excluded = self.excluded_integrations | {DOMAIN}
        now = dt_util.utcnow().isoformat()

        ci_by_device = {
            rec["ha_device_id"]: ci_id
            for ci_id, rec in self._records.items()
            if rec.get("ha_device_id")
        }
        ci_by_net_mac = {
            rec["mac"]: ci_id for ci_id, rec in self._records.items() if "mac" in rec
        }
        cis: dict[str, ConfigurationItem] = {}

        for device in dev_reg.devices.values():
            domains = self._device_domains(device)
            if domains and set(domains) <= excluded:
                continue

            ci_id = ci_by_device.get(device.id)
            if ci_id is None:
                ci_id = f"ci_{uuid.uuid4().hex[:12]}"
                self._records[ci_id] = {"ha_device_id": device.id, "first_seen": now}
                self._dirty = True
                ci_by_device[device.id] = ci_id
            record = self._records[ci_id]
            for kind, address in device.connections:
                if kind == dr.CONNECTION_NETWORK_MAC:
                    net_ci_id = ci_by_net_mac.pop(address.lower(), None)
                    if net_ci_id is not None:
                        self._absorb_record(record, self._records.pop(net_ci_id))

            entities = er.async_entries_for_device(ent_reg, device.id)
            area = area_reg.async_get_area(device.area_id) if device.area_id else None
            floor = (
                floor_reg.async_get_floor(area.floor_id)
                if area and area.floor_id
                else None
            )
            values: dict[str, Any] = {
                "name": device.name_by_user or device.name or device.id,
                "ci_class": classify(
                    domains,
                    device.entry_type,
                    device.identifiers,
                    {e.domain for e in entities},
                ),
                "manufacturer": device.manufacturer,
                "model": device.model,
                "firmware": device.sw_version,
                "hardware_version": device.hw_version,
                "serial_number": device.serial_number,
                "area": area.name if area else None,
                "configuration_url": device.configuration_url,
            }
            sources = {key: SOURCE_HA for key, val in values.items() if val}
            self._apply_overrides(record, values, sources)

            cis[ci_id] = ConfigurationItem(
                ci_id=ci_id,
                first_seen=record["first_seen"],
                ha_device_id=device.id,
                floor=floor.name if floor else None,
                labels=sorted(
                    label.name
                    for label_id in device.labels
                    if (label := label_reg.async_get_label(label_id))
                ),
                integrations=domains,
                interfaces=[
                    Interface(_CONNECTION_KINDS.get(kind, kind), address)
                    for kind, address in sorted(device.connections)
                ],
                capabilities=capabilities(entities),
                disabled=device.disabled_by is not None,
                sources=sources,
                **values,
            )

        # CIs whose HA device disappeared are kept (it is a CMDB), but flagged.
        for ci_id, record in self._records.items():
            if ci_id in cis or "mac" in record or "router" in record:
                continue
            old = self.cis.get(ci_id)
            if old is not None:
                old.present_in_ha = False
                old.present_in_network = False
                old.online = None
                old.ip_addresses = []
                cis[ci_id] = old

        self.cis = cis
        self.relationships = self._build_relationships(dev_reg, ci_by_device)
        self._merge_network(now)
        if self._dirty:
            # Only structural changes are saved right away; last_seen and
            # similar volatile data is written on shutdown (storage-friendly).
            self._dirty = False
            self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _new_record(self, now: str, **data: Any) -> str:
        ci_id = f"ci_{uuid.uuid4().hex[:12]}"
        self._records[ci_id] = {"first_seen": now, **data}
        self._dirty = True
        return ci_id

    def _merge_network(self, now: str) -> None:
        """Add router data: enrich known CIs, add devices only the router sees.

        Network-only devices are stored by MAC so they survive restarts. When
        a HA device later shows up with the same MAC, the HA CI takes over and
        manual overrides are carried across.
        """
        snapshot = self.network
        clients = snapshot.clients if snapshot else {}

        ci_by_mac: dict[str, str] = {}
        # Present HA devices first, so they win over removed ones.
        for ci in sorted(self.cis.values(), key=lambda c: not c.present_in_ha):
            if not ci.ha_device_id:
                continue
            for iface in ci.interfaces:
                if iface.kind == "mac":
                    ci_by_mac.setdefault(iface.address.lower(), ci.ci_id)

        # The router itself.
        router_ci_id: str | None = None
        if snapshot is not None:
            info = snapshot.router
            router_ci_id = next(
                (i for i, r in self._records.items() if r.get("router")), None
            ) or self._new_record(now, router=True)
            record = self._records[router_ci_id]
            values: dict[str, Any] = {
                "name": info.name,
                "ci_class": CLASS_NETWORK_DEVICE,
                "manufacturer": info.manufacturer,
                "model": info.model,
                "firmware": info.firmware,
                "configuration_url": info.configuration_url,
            }
            sources = {key: SOURCE_ROUTER for key, val in values.items() if val}
            self._apply_overrides(record, values, sources)
            self.cis[router_ci_id] = ConfigurationItem(
                ci_id=router_ci_id,
                first_seen=record["first_seen"],
                present_in_ha=False,
                present_in_network=True,
                online=True,
                last_seen=now,
                sources=sources,
                **values,
            )

        # Network-only devices, from the snapshot and from earlier runs.
        ci_by_record_mac = {
            rec["mac"]: ci_id for ci_id, rec in self._records.items() if "mac" in rec
        }
        for mac in clients.keys() - ci_by_mac.keys():
            if mac not in ci_by_record_mac:
                ci_by_record_mac[mac] = self._new_record(now, mac=mac)

        for mac, ci_id in ci_by_record_mac.items():
            record = self._records[ci_id]
            client = clients.get(mac)
            if client is not None:
                for key in ("hostname", "vendor"):
                    val = getattr(client, key)
                    if val and record.get(key) != val:
                        record[key] = val
                        self._dirty = True
            values = {
                "name": record.get("hostname")
                or (f"{record['vendor']} {mac}" if record.get("vendor") else mac),
                "ci_class": CLASS_UNKNOWN,
                "manufacturer": record.get("vendor"),
            }
            sources = {key: SOURCE_ROUTER for key, val in values.items() if val}
            self._apply_overrides(record, values, sources)
            self.cis[ci_id] = ConfigurationItem(
                ci_id=ci_id,
                first_seen=record["first_seen"],
                present_in_ha=False,
                interfaces=[Interface("mac", mac)],
                hostname=record.get("hostname"),
                last_seen=record.get("last_seen"),
                online=False if snapshot is not None else None,
                sources=sources,
                **values,
            )
            ci_by_mac[mac] = ci_id

        if snapshot is None:
            return

        # Enrich every CI the router knows with network data.
        has_parent = {r.from_ci for r in self.relationships}
        for mac, client in clients.items():
            ci = self.cis[ci_by_mac[mac]]
            ci.present_in_network = True
            for ip in client.ips:
                if ip not in ci.ip_addresses:
                    ci.ip_addresses.append(ip)
            ci.hostname = ci.hostname or client.hostname
            if client.ips:
                ci.sources.setdefault("ip_addresses", SOURCE_ROUTER)
            if client.online:
                ci.online = True
                ci.last_seen = now
                self._records[ci.ci_id]["last_seen"] = now
            elif ci.online is not True:
                ci.online = False
                ci.last_seen = self._records[ci.ci_id].get("last_seen")
            if router_ci_id and ci.ci_id not in has_parent:
                self.relationships.append(
                    Relationship(
                        ci.ci_id, router_ci_id, REL_CONNECTED_TO, SOURCE_ROUTER
                    )
                )
                has_parent.add(ci.ci_id)
        # HA devices with a MAC that the router does not list are offline.
        for ci in self.cis.values():
            if ci.online is None and any(i.kind == "mac" for i in ci.interfaces):
                ci.online = False
                ci.last_seen = self._records.get(ci.ci_id, {}).get("last_seen")

    def _absorb_record(self, target: dict[str, Any], record: dict[str, Any]) -> None:
        """Move a network-only record into the record of a HA device.

        Happens when HA learns a MAC that only the router knew before.
        """
        for key, val in record.get("overrides", {}).items():
            target.setdefault("overrides", {}).setdefault(key, val)
        target["first_seen"] = min(target["first_seen"], record["first_seen"])
        if "last_seen" in record:
            target.setdefault("last_seen", record["last_seen"])
        self._dirty = True

    @staticmethod
    def _apply_overrides(
        record: dict[str, Any], values: dict[str, Any], sources: dict[str, str]
    ) -> None:
        for key, val in record.get("overrides", {}).items():
            values[key] = val
            sources[key] = SOURCE_MANUAL

    def _device_domains(self, device: dr.DeviceEntry) -> list[str]:
        """Integration domains of a device, primary first."""
        domains: list[str] = []
        entry_ids = list(device.config_entries)
        if device.primary_config_entry in entry_ids:
            entry_ids.remove(device.primary_config_entry)
            entry_ids.insert(0, device.primary_config_entry)
        for entry_id in entry_ids:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry and entry.domain not in domains:
                domains.append(entry.domain)
        return domains

    def _build_relationships(
        self, dev_reg: dr.DeviceRegistry, ci_by_device: dict[str, str]
    ) -> list[Relationship]:
        relationships: list[Relationship] = []
        for ci in self.cis.values():
            if not ci.ha_device_id or not ci.present_in_ha:
                continue
            device = dev_reg.async_get(ci.ha_device_id)
            if device is None or device.via_device_id is None:
                continue
            parent_ci = ci_by_device.get(device.via_device_id)
            if parent_ci and parent_ci in self.cis:
                relationships.append(
                    Relationship(ci.ci_id, parent_ci, REL_CONNECTED_TO, SOURCE_HA)
                )
        return relationships

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {"records": self._records}

    async def async_flush(self) -> None:
        """Write pending changes to disk now."""
        await self._store.async_save(self._data_to_save())
