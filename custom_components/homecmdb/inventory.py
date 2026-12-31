"""Build the CMDB inventory from the Home Assistant registries."""

from __future__ import annotations

import ipaddress
import logging
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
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
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_loaded_integration
from homeassistant.util import dt as dt_util

from .adapters import NetworkClient, NetworkSnapshot, normalize_mac
from .adapters.devices import KIND_NEIGHBORS
from .address_use import is_ipv4, live_ips, shared_addresses
from .apphost import (
    DEVICE_CLASSES,
    LOOPBACK,
    entry_host,
    find_host,
    is_ip,
    is_local,
    is_software,
)
from .changes import ChangeLog
from .connection_merge import ConnectionMergeMixin, ci_macs
from .const import (
    CI_CLASSES,
    CLASS_APPLICATION,
    CLASS_CLIENT,
    CLASS_CONTAINER,
    CLASS_ENERGY_DEVICE,
    CLASS_FILE_SYSTEM,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_NETWORK_DEVICE,
    CLASS_OPERATING_SYSTEM,
    CLASS_SERVICE,
    CLASS_UNKNOWN,
    CLASS_VEHICLE,
    CLASS_VIRTUAL_MACHINE,
    CONF_CHANGE_DAYS,
    CONF_DISCOVERY_INTERVAL,
    CONF_ENERGY_ENABLED,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_FOLLOW_RANDOM_MAC,
    CONF_IPAM_SUBNETS,
    CONF_MESH_ENABLED,
    CONF_STALE_ACTION,
    CONF_WIFI_ENABLED,
    DEFAULT_CHANGE_DAYS,
    DOMAIN,
    HASSIO_SPECIAL,
    INTEGRATION_CLASS_MAP,
    MANUAL_REL_TYPES,
    PRIVATE_MAC_KEEP_DAYS,
    REBUILD_COOLDOWN,
    REL_CONNECTED_TO,
    REL_PART_OF,
    REL_READS,
    REL_RUNS_ON,
    SAVE_DELAY,
    SOURCE_CONNECTION,
    SOURCE_ENERGY,
    SOURCE_GUESS,
    SOURCE_HA,
    SOURCE_MANUAL,
    SOURCE_MESH,
    SOURCE_ROUTER,
    SOURCE_WIFI,
    STALE_REMOVE,
    STORAGE_KEY,
    STORAGE_VERSION,
    TRACKER_INTEGRATIONS,
    TRANSIENT_SPAN_HOURS,
    scan_interval,
    stale_days,
    transient_days,
)
from .cve import is_generic_model
from .duplicates import (
    REASON_SAME_VM,
    REASON_VM_ADDRESS,
    address_suggestions,
    configured_hosts,
    connection_suggestions,
    container_kind,
    name_suggestions,
    same_vm_pairs,
)
from .energy import (
    MBUS_METER_ROLES,
    METER_INFO_KEYS,
    METER_READER_INTEGRATIONS,
    READER_ROLES,
    ROLE_BATTERY,
    ROLE_BATTERY_GATEWAY,
    ROLE_ELECTRICITY_METER,
    ROLE_METER_READER,
    ROLE_MICRO_INVERTER,
    ROLE_SOLAR_GATEWAY,
    ROLE_SOLAR_INVERTER,
    ROLE_UPS,
    SOLAR_INTEGRATIONS,
    DeviceHints,
    decode_equipment_id,
    detect_role,
    entity_key,
    format_protocol,
    meter_facts,
)
from .energy_meters import lookup_meter, meter_code
from .guess import guess_class, host_key, is_random_mac
from .home_battery import (
    BATTERY_INTEGRATION_PREFIXES,
    BatteryEntity,
    BatteryFacts,
    make_key,
    read_battery,
)
from .ipam import parse_subnets, subnet_of
from .manuals import DOC_KINDS, async_remove_document, doc_field
from .mesh import (
    NeighborEntry,
    Zigbee2MqttMesh,
    build_tree,
    normalize_ieee,
    read_zha,
    read_zwave,
    z2m_ieee,
    zwave_key,
)
from .models import ConfigurationItem, Interface, Member, Relationship, Suggestion
from .names import improve_names
from .proxmox import (
    DOMAIN_PROXMOX,
    KIND_CLASS,
    KIND_CONTAINER,
    KIND_NODE,
    KIND_VM,
    SOURCE_PROXMOX,
    ProxmoxDevice,
    host_matches,
    other_machine,
    proxmox_kind,
    same_name,
    url_host,
)
from .reconcile import (
    NEAR_MAC_DISTANCE,
    REASON_MANUAL,
    Fragment,
    pair,
    reconcile,
)
from .rediscover import probe_host
from .registry import all_devices
from .run_state import read_run_states
from .services import derive_status, map_services
from .together import TogetherChecker, current
from .ups import read_ups
from .vehicles import is_vehicle
from .vm_fold import absorb, fold_virtual_machines, retarget
from .wifi import WifiSnapshot, read_wifi, wifi_sources

_LOGGER = logging.getLogger(__name__)
#: How many earlier private MACs of a device are kept (see old_macs).
MAX_OLD_MACS = 20
#: Addresses an item had before that are remembered.
MAX_FORMER_IPS = 5
#: How long the notice about such an address stays when the router itself no
#: longer lists it for the old device.
REUSE_NOTICE_DAYS = 7


def _ip_sort_key(ip: str) -> tuple[int, int]:
    """IPv4 first, then IPv6 global, then IPv6 link-local; order kept."""
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return (3, 0)
    if addr.version == 4:
        return (0, 0)
    return (2, 0) if addr.is_link_local else (1, 0)


SIGNAL_INVENTORY_UPDATED = f"{DOMAIN}_inventory_updated"

#: Classes that a vehicle integration's device can have for another reason:
#: the integration itself as a service, or software.
_SOFTWARE_CLASSES = frozenset(
    {
        CLASS_APPLICATION,
        CLASS_CONTAINER,
        CLASS_HYPERVISOR,
        CLASS_OPERATING_SYSTEM,
        CLASS_SERVICE,
        CLASS_VIRTUAL_MACHINE,
    }
)
#: What these report about a battery is never a home battery.
NO_BATTERY_CLASSES = frozenset(
    {
        CLASS_CLIENT,
        CLASS_CONTAINER,
        CLASS_HYPERVISOR,
        CLASS_MEDIA_DEVICE,
        CLASS_NETWORK_DEVICE,
        CLASS_VEHICLE,
        CLASS_VIRTUAL_MACHINE,
    }
)
# Record keys of CIs made from a connection's data.
CONNECTION_RECORD_KEYS = (
    "connection",
    "pve_node",
    "pve_host",
    "pve_guest",
    "pci",
    "pve_nic",
    "pve_disk",
    "omv_disk",
    "omv_filesystem",
    "omv_share",
    "nas_guest",
    "docker_machine",
    "docker_engine",
    "docker_container",
    "docker_stack",
)

# Life cycle fields: only ever entered by hand (no source supplies them).
DATE_FIELDS = frozenset({"purchase_date", "warranty_until", "end_of_life"})
LIFECYCLE_FIELDS = frozenset(
    {
        *DATE_FIELDS,
        "purchased_from",
        "purchase_price",
        "manual_url",
        "manual_file",
        "invoice_file",
        "notes",
    }
)

# What a connection knows better than the integration it was merged with.
_TAKEN_FROM_CONNECTION = ("ci_class", "model", "firmware")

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
        "icon",
        *LIFECYCLE_FIELDS,
    }
)

_MDI = re.compile(r"^mdi:[a-z0-9]+(?:-[a-z0-9]+)*$")
_DATA_PNG = re.compile(r"^data:image/png;base64,[A-Za-z0-9+/=]+$")
_LOCAL = re.compile(r"^/(?:local|api/image/serve)/[A-Za-z0-9_\-./%]+$")
ICON_MAX = 40000  # characters; the panel shrinks uploads to 64x64 PNG


def validate_icon(value: Any) -> str | None:
    """An icon is an mdi name, a /local/ path or a small PNG data URL."""
    if value in (None, ""):
        return None
    value = str(value).strip()
    if len(value) > ICON_MAX:
        raise ValueError("Icon image too large")
    if ".." in value or not (
        _MDI.match(value) or _DATA_PNG.match(value) or _LOCAL.match(value)
    ):
        raise ValueError("Use mdi:<name>, a /local/ file or an uploaded image")
    return value


def validate_lifecycle(field: str, value: Any) -> Any:
    """Check and normalise a life cycle value; other fields pass unchanged."""
    if field not in LIFECYCLE_FIELDS or value in (None, ""):
        return value
    if field in DATE_FIELDS:
        try:
            return date.fromisoformat(str(value).strip()).isoformat()
        except ValueError as err:
            raise ValueError(f"{field}: use a date like 2026-12-31") from err
    if field == "purchase_price":
        try:
            price = float(str(value).replace(",", ".").strip())
        except ValueError as err:
            raise ValueError("purchase_price: not a number") from err
        if price < 0:
            raise ValueError("purchase_price: not a number")
        return round(price, 2)
    if field == "manual_url" and not re.match(r"^https?://", str(value).strip()):
        raise ValueError("manual_url: use a link starting with http:// or https://")
    if field == "notes":
        return str(value)[:2000]
    return value


_CONNECTION_KINDS = {
    dr.CONNECTION_NETWORK_MAC: "mac",
    dr.CONNECTION_ZIGBEE: "zigbee",
    dr.CONNECTION_BLUETOOTH: "bluetooth",
    dr.CONNECTION_UPNP: "upnp",
}


_TAG_WORDS = ("tag", "tracker", "finder")


def _is_tag(model: str | None) -> bool:
    """Tracker tags by model: "SmartTag2", "AirTag", "Tracker Pro"."""
    for word in re.findall(r"[a-z]+", (model or "").lower()):
        if any(word == w or word.endswith(w) for w in _TAG_WORDS):
            return True
    return False


def classify(
    domains: list[str],
    entry_type: dr.DeviceEntryType | None,
    identifiers: set[tuple[str, str]],
    entity_domains: set[str],
    model: str | None = None,
) -> str:
    """Derive a CI class from what HA knows about a device."""
    if kind := proxmox_kind(identifiers, model):
        return KIND_CLASS[kind]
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
    if "device_tracker" in entity_domains and _is_tag(model):
        # A Bluetooth/UWB tracker tag reports a location like a phone does,
        # but is a small IoT device.
        return CLASS_IOT_DEVICE
    if "device_tracker" in entity_domains and "sensor" in entity_domains:
        return CLASS_CLIENT
    return CLASS_HARDWARE


def classify_with_reason(
    domains: list[str],
    entry_type: dr.DeviceEntryType | None,
    identifiers: set[tuple[str, str]],
    entity_domains: set[str],
    model: str | None = None,
    *,
    name: str | None = None,
    manufacturer: str | None = None,
    macs: list[str] | None = None,
) -> tuple[str, str | None]:
    """Class plus, when only a generic guess helped, the reason of the guess.

    The integration and entity rules come first. Only when they fall back to
    plain hardware do the generic hints (model, name, vendor) get a say.
    """
    ci_class = classify(domains, entry_type, identifiers, entity_domains, model)
    if ci_class not in (CLASS_VIRTUAL_MACHINE, CLASS_CONTAINER) and not any(
        i[0] == "hassio" for i in identifiers
    ):
        # Before the entities get a say: a container with a restart switch
        # is not a smart plug.
        kind = container_kind(identifiers, name, manufacturer, model)
        if kind:
            return CLASS_CONTAINER if kind == "container" else CLASS_APPLICATION, None
    if ci_class != CLASS_HARDWARE:
        return ci_class, None
    if any(d == "hassio" for d, _ in identifiers) or proxmox_kind(identifiers, model):
        return ci_class, None
    guess = guess_class(hostname=name, vendor=manufacturer, model=model)
    if guess is None or guess.reason == "random_mac":
        return ci_class, None
    # For a Home Assistant device the "host name" is its device name.
    return guess.ci_class, "name" if guess.reason == "hostname" else guess.reason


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


def device_entry_ids(device: dr.DeviceEntry) -> list[str]:
    """Config entry ids of a device, primary first.

    Newer Home Assistant versions give a device a single ``config_entry_id``
    and deprecate ``config_entries``/``primary_config_entry`` (removed in
    2027.10). Older versions only have the latter.
    """
    # Look on the class, so the deprecated attributes are never touched.
    if hasattr(type(device), "config_entry_id"):
        entry_id = device.config_entry_id
        return [entry_id] if entry_id else []
    entry_ids = list(device.config_entries)
    primary = device.primary_config_entry
    if primary in entry_ids:
        entry_ids.remove(primary)
        entry_ids.insert(0, primary)
    return entry_ids


@dataclass(slots=True)
class _Part:
    """One HA device and what was read for it during a rebuild."""

    device: dr.DeviceEntry
    record: dict[str, Any]
    domains: list[str]
    entities: list[er.RegistryEntry]
    area: str | None
    floor: str | None
    labels: list[str]
    interfaces: list[Interface]
    fragment: Fragment


#: Integrations whose top device is a radio stick in the HA machine.
RADIO_COORDINATOR_DOMAINS = frozenset({"zha", "deconz", "zwave_js"})
#: Integrations for USB radio sticks (Home Assistant Connect ZBT-1/ZBT-2).
USB_STICK_DOMAINS = frozenset(
    {"homeassistant_sky_connect", "homeassistant_connect_zbt2"}
)


#: Integrations whose devices are Thread border routers.
THREAD_BORDER_ROUTER_DOMAINS = frozenset({"otbr", "thread"})
_ZIGBEE_DOMAINS = frozenset({"zha", "deconz", "zigbee2mqtt"})
_ZWAVE_DOMAINS = frozenset({"zwave_js", "zwave_me"})


def radio_transport(
    domains: list[str],
    interfaces: list[Interface],
    entities: list[er.RegistryEntry],
) -> tuple[str | None, str | None]:
    """How a device talks: thread / wifi / zigbee / zwave / bluetooth.

    Uses generic diagnostics: entities whose translation key names Thread or
    wifi diagnostics (Matter reports these per device), radio addresses and
    radio integrations. Returns the transport and, for Thread, the entity
    with the Thread network name. Wifi or ethernet from an access point
    system is filled in later.
    """
    keys = {e.translation_key or "" for e in entities}
    if any(k.startswith("thread_") for k in keys):
        name_entity = next(
            (e for e in entities if e.translation_key == "thread_network_name"), None
        )
        return "thread", name_entity.entity_id if name_entity else ""
    if any(k.startswith("wifi_") for k in keys):
        return "wifi", None
    kinds = {i.kind for i in interfaces}
    if "zigbee" in kinds or (domains and domains[0] in _ZIGBEE_DOMAINS):
        return "zigbee", None
    if domains and domains[0] in _ZWAVE_DOMAINS:
        return "zwave", None
    if kinds == {"bluetooth"}:
        return "bluetooth", None
    return None, None


def _entity_key(entry: er.RegistryEntry) -> str | None:
    """Translation key, or the meter key an ESPHome-style name implies."""
    return entity_key(
        entry.translation_key, entry.original_name or entry.name, entry.unique_id
    )


class InventoryManager(ConnectionMergeMixin):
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
        self.services: dict[str, list[str]] = {}
        self.port_scanner: Any = None  # PortScanner, set by async_setup_entry
        self.outdated: Any = None  # OutdatedChecker when a module is on
        self.suggestions: list[Suggestion] = []
        # Addresses that went to another device: {"ip", "current", "former"}
        # with (MAC, CI id) pairs (see address_use.py).
        self.reassigned_addresses: list[dict[str, Any]] = []
        self.address_mismatches: list[dict[str, Any]] = []
        # (network item, VM) with only the address in common: suggestions.
        self._vm_by_address: list[tuple[str, str]] = []
        # MACs that are online, or have a DHCP lease or reservation.
        self._macs_in_use: set[str] = set()
        # Deleted by the user while a source still listed the MAC: MAC -> when.
        self._forgotten: dict[str, str] = {}
        # Manual identification decisions, as pairs of record ids.
        self._links: set[tuple[str, str]] = set()
        self._splits: set[tuple[str, str]] = set()
        self._member_of: dict[str, str] = {}  # record id -> CI id
        self._group_members: dict[str, list[str]] = {}  # CI id -> record ids
        # Virtual machines folded into the system running in them (vm_fold).
        self._folded: dict[str, list[str]] = {}  # system CI id -> VM CI ids
        self._fold_into: dict[str, str] = {}  # VM CI id -> system CI id
        self.together: TogetherChecker | None = None  # set by async_setup_entry
        self._same_vm: list[Suggestion] = []  # systems found on one VM
        # Latest snapshot from the router adapter, if one is configured.
        self.network: NetworkSnapshot | None = None
        # What access point systems (TP-Link Deco, ...) report, if any.
        self.wifi: WifiSnapshot | None = None
        self._dirty = False
        self.router: Any = None  # RouterCoordinator when a router is set up
        self.router_ci_id: str | None = None
        # Connection id -> ConnectionCoordinator (Proxmox VE, switches, ...).
        self.connections: dict[str, Any] = {}
        # Zigbee2MQTT network maps (ZHA's topology is read on each rebuild).
        self.z2m_mesh: Zigbee2MqttMesh | None = None
        self.cve: Any = None  # CveChecker when the vulnerability module is on
        self.certs: Any = None  # CertChecker when the certificate module is on
        self.backups: Any = None  # BackupManager
        self.report: Any = None  # WeeklyReport when the report module is on
        self.changes = ChangeLog(
            hass, int(entry.options.get(CONF_CHANGE_DAYS, DEFAULT_CHANGE_DAYS))
        )
        # CI id -> entity with the name of the Thread network it is in.
        self._thread_entities: dict[str, str] = {}
        self._ha_machine: str | None = None  # CI of the HA machine (host)
        self._unsubs: list[Callable[[], None]] = []
        # Run states of VMs / containers came from HA entities (run_state.py).
        self._ha_run_states = False
        self._debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=REBUILD_COOLDOWN,
            immediate=False,
            function=self._async_rebuild_and_notify,
        )

    async def async_setup(self) -> None:
        """Load stored data, build the inventory and start listening."""
        stored = await self._store.async_load()
        self._records = (stored or {}).get("records", {})
        self._links = {pair(*p) for p in (stored or {}).get("links", [])}
        self._splits = {pair(*p) for p in (stored or {}).get("splits", [])}
        # Relations added by hand: [from CI, type, to CI].
        self._manual_relations: list[list[str]] = (stored or {}).get("relations", [])
        # Map icon per class, chosen by hand: {"network_device": "mdi:router"}.
        self.class_icons: dict[str, str] = (stored or {}).get("class_icons", {})
        self._forgotten = (stored or {}).get("forgotten", {})
        await self.changes.async_setup()
        self.async_rebuild()
        for event in (
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            ar.EVENT_AREA_REGISTRY_UPDATED,
            fr.EVENT_FLOOR_REGISTRY_UPDATED,
            lr.EVENT_LABEL_REGISTRY_UPDATED,
        ):
            self._unsubs.append(self.hass.bus.async_listen(event, self._on_change))
        if seconds := scan_interval(self.entry.options, CONF_DISCOVERY_INTERVAL):
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._on_wifi_tick, timedelta(seconds=seconds)
                )
            )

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

    @callback
    def _on_wifi_tick(self, _now: Any) -> None:
        """Pick up roaming clients and started or stopped machines; the
        router poll already rebuilds."""
        if self._mesh_entries_available() or (
            self._ha_run_states and self.router is None
        ):
            self._debouncer.async_schedule_call()
            return
        if self.router is not None:
            return
        if wifi_sources(self.hass, self.excluded_integrations):
            self._debouncer.async_schedule_call()

    async def _async_rebuild_and_notify(self) -> None:
        self.async_rebuild()
        async_dispatcher_send(self.hass, SIGNAL_INVENTORY_UPDATED)

    async def async_scan(self) -> None:
        """Scan now: poll the router (if any), then rebuild and notify."""
        for coordinator in self.connections.values():
            await coordinator.async_refresh()
        if self.router is not None:
            # The coordinator listener rebuilds when the poll succeeds.
            await self.router.async_refresh()
            if self.router.last_update_success:
                return
        await self._async_rebuild_and_notify()

    async def async_rediscover(self, ci_id: str) -> dict[str, Any]:
        """Discover one item again (the "Rediscover" button of an item).

        Polls the router and the connections that log in on this item,
        tries whether its addresses answer (see rediscover.py), rebuilds,
        and checks its certificate again. Returns what was found.
        """
        ci = self.cis.get(ci_id)
        if ci is None:
            raise ValueError(f"Unknown CI {ci_id}")
        refreshed = 0
        for coordinator in self.connections.values():
            host = getattr(getattr(coordinator, "adapter", None), "host", None)
            if host and (host in ci.ip_addresses or host == ci.hostname):
                await coordinator.async_refresh()
                refreshed += 1
        router_ok: bool | None = None
        if self.router is not None:
            await self.router.async_refresh()
            router_ok = self.router.last_update_success
        await self._async_rebuild_and_notify()
        ci = self.cis.get(ci_id, ci)
        address = await probe_host(ci.ip_addresses) if ci.ip_addresses else None
        if address is not None and (record := self._records.get(ci_id)) is not None:
            record["last_seen"] = dt_util.utcnow().isoformat()
            await self._async_rebuild_and_notify()
            ci = self.cis.get(ci_id, ci)
        certificate = False
        if self.certs is not None and ci_id in self.certs.targets():
            await self.certs.async_check(only=ci_id)
            certificate = True
        return {
            "addresses": list(ci.ip_addresses),
            "reachable": None if not ci.ip_addresses else address is not None,
            "address": address,
            "router_ok": router_ok,
            "connections": refreshed,
            "certificate": certificate,
            "last_seen": ci.last_seen,
        }

    @callback
    def async_connection_updated(self) -> None:
        """A connection has new data: rebuild soon (batched)."""
        self._debouncer.async_schedule_call()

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
    def async_set_overrides(self, ci_id: str, values: dict[str, Any]) -> None:
        """Set or clear (None/"") several manual values of a CI at once.

        For a merged CI the value is stored on the CI's own record; clearing
        a field also clears it on the other members, so that "automatic"
        really shows what the sources say again.
        """
        members = self._members(ci_id)
        values = dict(values)
        if "ip" in values:
            self._set_manual_ip(ci_id, values.pop("ip"))
        for field, value in values.items():
            if field not in OVERRIDABLE_FIELDS:
                raise ValueError(f"Field {field} cannot be overridden")
            if field == "ci_class" and value and value not in CI_CLASSES:
                raise ValueError(f"Unknown class {value}")
        values = {f: validate_lifecycle(f, v) for f, v in values.items()}
        if "icon" in values:
            values["icon"] = validate_icon(values["icon"])
        for kind in DOC_KINDS:
            field = doc_field(kind)
            if field not in values:
                continue
            if values[field] is not None:
                raise ValueError(f"Upload a file for {field} instead")
            if getattr(self.cis[ci_id], field):
                async_remove_document(self.hass, kind, ci_id)
        record = self._records[ci_id]
        for field, value in values.items():
            if isinstance(value, str):
                value = value.strip()
            for member in members:
                if member != ci_id:
                    self._records[member].get("overrides", {}).pop(field, None)
            overrides = record.setdefault("overrides", {})
            if value in (None, ""):
                overrides.pop(field, None)
            else:
                overrides[field] = value
            if not overrides:
                record.pop("overrides", None)
        self._dirty = True
        self.async_rebuild()

    @callback
    def async_set_class_icon(self, ci_class: str, icon: str | None) -> None:
        """Map icon for every CI of a class (None = the built-in icons)."""
        if ci_class not in CI_CLASSES:
            raise ValueError(f"Unknown class {ci_class}")
        icon = validate_icon(icon)
        if icon:
            self.class_icons[ci_class] = icon
        else:
            self.class_icons.pop(ci_class, None)
        self._dirty = True
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _set_manual_ip(self, ci_id: str, ip: str | None) -> None:
        """Change or clear the fixed IP address of an item added by hand."""
        record = self._records[ci_id]
        if not record.get("manual"):
            raise ValueError("Only items added by hand have an IP address to edit")
        ip = (ip or "").strip()
        if not ip:
            record.pop("ip", None)
            return
        try:
            record["ip"] = str(ipaddress.ip_address(ip))
        except ValueError as err:
            raise ValueError(f"Invalid IP address {ip}") from err

    @callback
    def async_set_document(self, ci_id: str, kind: str, name: str | None) -> None:
        """Record (or clear) an uploaded document of a CI (see manuals.py)."""
        field = doc_field(kind)
        members = self._members(ci_id)
        for member in members:
            self._records[member].get("overrides", {}).pop(field, None)
            if not self._records[member].get("overrides", True):
                self._records[member].pop("overrides", None)
        if name:
            self._records[ci_id].setdefault("overrides", {})[field] = name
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
        parts: dict[str, _Part] = {}
        self._thread_entities = {}

        for device in all_devices(dev_reg):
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
            extra_macs = _extra_device_macs(device, record)
            for address in [
                *(a for k, a in device.connections if k == dr.CONNECTION_NETWORK_MAC),
                *extra_macs,
            ]:
                net_ci_id = ci_by_net_mac.pop(address.lower(), None)
                if net_ci_id is not None and net_ci_id != ci_id:
                    self._absorb_record(record, self._records.pop(net_ci_id))

            entities = er.async_entries_for_device(ent_reg, device.id)
            area = area_reg.async_get_area(device.area_id) if device.area_id else None
            floor = (
                floor_reg.async_get_floor(area.floor_id)
                if area and area.floor_id
                else None
            )
            interfaces = [
                Interface(_CONNECTION_KINDS.get(kind, kind), address)
                for kind, address in sorted(device.connections)
            ]
            interfaces += [Interface("mac", mac) for mac in extra_macs]
            service = device.entry_type is dr.DeviceEntryType.SERVICE or any(
                d == "hassio" for d, _ in device.identifiers
            )
            parts[ci_id] = _Part(
                device=device,
                record=record,
                domains=domains,
                entities=entities,
                area=area.name if area else None,
                floor=floor.name if floor else None,
                labels=[
                    label.name
                    for label_id in device.labels
                    if (label := label_reg.async_get_label(label_id))
                ],
                interfaces=interfaces,
                fragment=Fragment(
                    ci_id=ci_id,
                    name=device.name_by_user or device.name or "",
                    domains=domains,
                    manufacturer=device.manufacturer,
                    connections={(i.kind, i.address) for i in interfaces},
                    identifiers=set(device.identifiers),
                    serial_number=device.serial_number,
                    model=device.model,
                    auto=not service,
                ),
            )

        # Network-only records take part too (manual merges, name suggestions).
        fragments = [p.fragment for p in parts.values()]
        for ci_id, record in self._records.items():
            if "mac" in record:
                fragments.append(
                    Fragment(
                        ci_id=ci_id,
                        name=record.get("hostname") or "",
                        manufacturer=record.get("vendor"),
                        connections={("mac", record["mac"])},
                        network_only=True,
                    )
                )
        result = reconcile(fragments, self._links, self._splits)
        self._member_of = {}
        self._group_members = {}
        self.suggestions = []
        used: set[str] = set()
        groups = sorted(result.groups, key=len)  # singletons claim their id first
        for members in groups:
            device_members = [m for m in members if m in parts]
            if not device_members:
                continue  # network-only records stay network CIs
            gid = self._group_id(members, parts, used)
            used.add(gid)
            for member in members:
                self._member_of[member] = gid
                record = self._records[member]
                if len(members) > 1 and record.get("group") != gid:
                    record["group"] = gid
                    self._dirty = True
                elif len(members) == 1 and "group" in record and member == gid:
                    record.pop("group")
                    self._dirty = True
            self._group_members[gid] = members
            for member in device_members:
                ci_by_device[parts[member].device.id] = gid
            cis[gid] = self._build_ci(
                gid, [parts[m] for m in device_members], members, result.reasons
            )
        for a, b, reason in result.suggestions:
            ga, gb = self._member_of.get(a, a), self._member_of.get(b, b)
            if ga != gb:
                self.suggestions.append(Suggestion(ga, gb, reason))

        # CIs whose HA device disappeared are kept (it is a CMDB), but flagged.
        for ci_id, record in self._records.items():
            if ci_id in cis or "mac" in record or "router" in record:
                continue
            if any(
                k in record for k in ("thread_network", "energy_meter", "home_battery")
            ):
                continue
            if "proxmox_host" in record or "app_host" in record:
                continue
            if any(key in record for key in CONNECTION_RECORD_KEYS):
                continue  # made from a connection's data (rebuilt each time)
            if record.get("manual"):
                continue
            if ci_id in self._member_of:
                continue  # part of a merged CI
            old = self.cis.get(ci_id)
            if old is not None:
                old.present_in_ha = False
                old.present_in_network = False
                old.online = None
                old.ip_addresses = []
                cis[ci_id] = old

        self.cis = cis
        self.relationships = self._build_relationships(dev_reg, ci_by_device)
        self.wifi = (
            read_wifi(self.hass, excluded)
            if self.entry.options.get(CONF_WIFI_ENABLED, True)
            else None
        )
        self.reassigned_addresses = []
        self.address_mismatches = []
        self._vm_by_address = []
        self._merge_network(now)
        self._clean_names()
        self._merge_proxmox(dev_reg, now)
        self._merge_connections(now)
        self._ha_run_states = read_run_states(self.hass, self.cis.values())
        self._link_home_assistant(dev_reg)
        self._merge_mesh(dev_reg)
        self._link_extra_interfaces()
        self._link_thread(now)
        self._merge_energy(dev_reg, now)
        self._merge_manual()
        self._add_manual_relations()
        self._link_app_hosts(dev_reg, now)
        self._fold_vms()
        self._fold_linked()
        self._clean_names()
        self._suggest_more(dev_reg)
        self._assign_subnets()
        if self.outdated is not None:
            self.outdated.async_apply(self.cis)
        self._ha_last_seen()
        self._mark_stale(now)
        self._mark_left()
        improve_names(
            self.cis,
            self._place_names(),
            self.hass.config.location_name,
            dutch=(self.hass.config.language or "en").lower().startswith("nl"),
        )
        self.suggestions += self._new_suggestions(name_suggestions(self.cis))
        if self.port_scanner is not None:
            self.port_scanner.async_apply(self.cis)
        for ci in self.cis.values():
            ci.removable = self._is_removable(ci)
        self.services = map_services(self.cis, self.relationships)
        derive_status(self.cis, self.relationships)
        self.changes.async_update(self.cis, self.relationships, dt_util.utcnow())
        if self._dirty:
            # Only structural changes are saved right away; last_seen and
            # similar volatile data is written on shutdown (storage-friendly).
            self._dirty = False
            self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _place_names(self) -> set[str]:
        """Names of the areas and floors: a place, not a device."""
        return {
            *(a.name for a in ar.async_get(self.hass).async_list_areas()),
            *(f.name for f in fr.async_get(self.hass).async_list_floors()),
        }

    def _ha_last_seen(self) -> None:
        """ "Last seen" for every CI with Home Assistant devices.

        The newest moment one of its entities reported (``last_reported``,
        also when the value stayed the same) while not unavailable; when all
        are unavailable, the moment they became so. The network's last
        sighting (router, wifi) is kept when it is newer.
        """
        ent_reg = er.async_get(self.hass)
        for ci in self.cis.values():
            if ci.last_seen:
                ci.last_seen_source = ci.last_seen_source or "network"
            if not ci.present_in_ha or not ci.ha_device_id:
                continue
            seen: datetime | None = None
            gone: datetime | None = None
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                for entry in er.async_entries_for_device(ent_reg, device_id):
                    state = self.hass.states.get(entry.entity_id)
                    if state is None:
                        continue
                    if state.state == "unavailable":
                        gone = max(filter(None, (gone, state.last_changed)))
                        continue
                    when = getattr(state, "last_reported", None) or state.last_updated
                    seen = max(filter(None, (seen, when)))
            when = seen or gone
            if when is None:
                continue
            text = when.isoformat()
            if not ci.last_seen or text > ci.last_seen:
                ci.last_seen = text
                ci.last_seen_source = "home_assistant"

    def _assign_subnets(self) -> None:
        """Put every CI with a private IPv4 address in its subnet."""
        subnets = parse_subnets(self.entry.options.get(CONF_IPAM_SUBNETS))
        for ci in self.cis.values():
            ci.subnet = next(
                (net for ip in ci.ip_addresses if (net := subnet_of(ip, subnets))),
                None,
            )

    def _mark_stale(self, now: str) -> None:
        """Hide or forget items that have been gone longer than the setting.

        Gone means: a network-only item that is not online (since its last
        sighting), or an item whose Home Assistant device was removed (since
        that was noticed). Items that are only hidden come back by
        themselves when they show up again. "Forget" only deletes items
        without anything entered by hand (overrides, merges, relations);
        those are hidden instead, so no work is lost. A network-only item
        seen for less than TRANSIENT_SPAN_HOURS (one visit, a private MAC
        that changed) is "transient" and goes after ``transient_days``.
        """
        days = stale_days(self.entry.options)
        short_days = transient_days(self.entry.options)
        now_dt = dt_util.parse_datetime(now)
        for ci_id, ci in self.cis.items():
            ci.stale = False
            ci.transient = False
            record = self._records.get(ci_id) or {}
            macs = [i.address for i in ci.interfaces if i.kind == "mac"]
            ci.random_mac = bool(
                not ci.ha_device_id
                and "mac" in record
                and macs
                and all(is_random_mac(m) for m in macs)
            )
        if not days and not short_days:
            return
        limit = now_dt - timedelta(days=days) if days else None
        short_limit = now_dt - timedelta(days=short_days) if short_days else None
        span = timedelta(hours=TRANSIENT_SPAN_HOURS)
        forget = self.entry.options.get(CONF_STALE_ACTION) == STALE_REMOVE
        in_manual_relation = {c for rel in self._manual_relations for c in rel[::2]}
        removed: set[str] = set()
        for ci_id, ci in self.cis.items():
            record = self._records.get(ci_id)
            if record is None or record.get("manual") or record.get("router"):
                continue
            if "thread_network" in record:
                continue
            if ci.ha_device_id:
                gone = not ci.present_in_ha
                if not gone:
                    if record.pop("gone_since", None):
                        self._dirty = True
                    continue
                if "gone_since" not in record:
                    record["gone_since"] = now
                    self._dirty = True
                since = record["gone_since"]
            elif "mac" in record:
                if ci.online:
                    continue
                since = ci.last_seen or record.get("last_seen") or ci.first_seen
                # Seen only briefly: one visit, or one of many private MACs
                # that could not be tied to a device. Hidden sooner.
                first = dt_util.parse_datetime(ci.first_seen)
                last = dt_util.parse_datetime(since)
                # A private (random) MAC that went away: phones and watches
                # pick a new one now and then, so the old one rarely comes
                # back. Cleaned up as soon as a brief visit is.
                throwaway = ci.random_mac and not ci.previous_macs
                if (
                    short_limit is not None
                    and first is not None
                    and last is not None
                    and (last - first < span or throwaway)
                    and not record.get("overrides")
                    and not ci.previous_macs
                ):
                    ci.transient = True
                    # Whichever setting hides it first.
                    keep = short_limit
                    if throwaway:
                        # In use for days: a phone's fixed address on this
                        # network, that may only be away for the weekend.
                        used = min(last - first, timedelta(days=PRIVATE_MAC_KEEP_DAYS))
                        keep = min(short_limit, now_dt - used)
                    limit_for_ci = max(filter(None, (limit, keep)))
                else:
                    throwaway = False
                    limit_for_ci = limit
                if last is None or limit_for_ci is None or last > limit_for_ci:
                    continue
                ci.stale = True
                if (forget or throwaway) and self._may_forget(
                    ci_id, record, in_manual_relation
                ):
                    removed.add(ci_id)
                continue
            else:
                continue
            seen = dt_util.parse_datetime(since)
            if seen is None or limit is None or seen > limit:
                continue
            ci.stale = True
            if forget and self._may_forget(ci_id, record, in_manual_relation):
                removed.add(ci_id)
        if not removed:
            return
        for ci_id in removed:
            del self.cis[ci_id]
            del self._records[ci_id]
        self.relationships = [
            r
            for r in self.relationships
            if r.from_ci not in removed and r.to_ci not in removed
        ]
        self.suggestions = [
            s
            for s in self.suggestions
            if s.ci_a not in removed and s.ci_b not in removed
        ]
        self._dirty = True
        _LOGGER.info("Forgot %d items that were gone", len(removed))

    def _mark_left(self) -> None:
        """Old items without a lease or reservation are not on the network.

        A router or wifi system can go on listing a device that left long ago.
        Waits for the router's answer: without it nobody knows about leases.
        """
        if self.router is not None and self.network is None:
            return
        left: set[str] = set()
        for ci_id, ci in self.cis.items():
            macs = ci_macs(ci)
            if (
                ci.stale
                and ci.present_in_network
                and macs
                and not ci.online
                and not ci.connection
                and macs.isdisjoint(self._macs_in_use)
            ):
                ci.present_in_network = False
                left.add(ci_id)
        if left:
            self.relationships = [
                r
                for r in self.relationships
                if r.from_ci not in left
                or r.type != REL_CONNECTED_TO
                or r.source not in (SOURCE_ROUTER, SOURCE_WIFI)
            ]

    def _may_forget(
        self, ci_id: str, record: dict[str, Any], in_manual_relation: set[str]
    ) -> bool:
        """Nothing entered by hand would be lost by forgetting this item."""
        return (
            not record.get("overrides")
            and ci_id not in self._group_members
            and ci_id not in in_manual_relation
            and not any(ci_id in link for link in self._links | self._splits)
        )

    def _clean_names(self) -> None:
        """Drop control characters and extra spaces that some devices send
        (e.g. a form feed in a mesh node's name)."""
        for ci in self.cis.values():
            if ci.name and (clean := " ".join(ci.name.split())) != ci.name:
                ci.name = clean or ci.ci_id

    def _group_id(
        self, members: list[str], parts: dict[str, _Part], used: set[str]
    ) -> str:
        """Pick a stable CI id for a group of records.

        The id stored in the members ("group") is kept, also when the device
        it came from has gone, so links and overrides keep pointing at it.
        """
        stored = Counter(
            gid
            for m in members
            if (gid := self._records[m].get("group"))
            and gid in self._records
            and "mac" not in self._records[gid]
            and gid not in used
            and (gid in members or gid not in parts)
        )
        if stored:
            return stored.most_common(1)[0][0]
        candidates = [m for m in members if m in parts and m not in used]
        candidates.sort(key=lambda m: (self._records[m]["first_seen"], m))
        return candidates[0] if candidates else members[0]

    def _build_ci(
        self,
        gid: str,
        parts: list[_Part],
        members: list[str],
        reasons: dict[str, set[str]],
    ) -> ConfigurationItem:
        """Combine one or more HA devices into one CI."""

        def richness(part: _Part) -> tuple:
            dev = part.device
            filled = sum(
                1
                for v in (
                    dev.manufacturer,
                    dev.model,
                    dev.sw_version,
                    dev.serial_number,
                )
                if v
            )
            return (
                dev.name_by_user is None,
                dev.disabled_by is not None,
                -filled,
                part.record["first_seen"],
            )

        parts = sorted(parts, key=richness)
        first = parts[0]

        def pick(getter: Callable[[_Part], Any]) -> Any:
            return next((v for p in parts if (v := getter(p))), None)

        domains: list[str] = []
        identifiers: set[tuple[str, str]] = set()
        entity_domains: set[str] = set()
        entities: list[er.RegistryEntry] = []
        interfaces: list[Interface] = []
        labels: set[str] = set()
        for part in parts:
            domains += [d for d in part.domains if d not in domains]
            identifiers |= part.device.identifiers
            entities += part.entities
            entity_domains |= {e.domain for e in part.entities}
            labels.update(part.labels)
            interfaces += [i for i in part.interfaces if i not in interfaces]
        # Network-only records merged in by the user add their MAC.
        for member in members:
            mac = self._records[member].get("mac")
            if mac and Interface("mac", mac) not in interfaces:
                interfaces.append(Interface("mac", mac))
        all_service = all(
            p.device.entry_type is dr.DeviceEntryType.SERVICE for p in parts
        )
        values: dict[str, Any] = {
            "name": pick(lambda p: p.device.name_by_user)
            or pick(lambda p: p.device.name)
            or first.device.id,
            "ci_class": None,  # below
            "manufacturer": pick(lambda p: p.device.manufacturer),
            "model": pick(lambda p: p.device.model),
            "firmware": pick(_firmware),
            "hardware_version": pick(lambda p: p.device.hw_version),
            "serial_number": pick(lambda p: p.device.serial_number),
            "area": pick(lambda p: p.area),
            "configuration_url": pick(lambda p: p.device.configuration_url),
        }
        # A client device that a router integration only created to hang its
        # tracker on (FRITZ!Box, UniFi, ASUSWRT, ...) is not a router itself.
        class_domains = [
            d
            for d in domains
            if d not in TRACKER_INTEGRATIONS
            or any(i_domain == d for i_domain, _ in identifiers)
            or any(e.platform == d and e.domain != "device_tracker" for e in entities)
        ]
        ci_class, class_reason = classify_with_reason(
            class_domains,
            dr.DeviceEntryType.SERVICE if all_service else None,
            identifiers,
            entity_domains,
            values["model"],
            name=values["name"],
            manufacturer=values["manufacturer"],
        )
        if ci_class not in _SOFTWARE_CLASSES and is_vehicle(
            class_domains,
            self._categories(class_domains),
            identifiers,
            entity_domains,
            serial=values["serial_number"],
            name=values["name"],
            model=values["model"],
        ):
            ci_class, class_reason = CLASS_VEHICLE, None
        values["ci_class"] = ci_class
        sources = {key: SOURCE_HA for key, val in values.items() if val}
        if class_reason:
            sources["ci_class"] = SOURCE_GUESS
        # Overrides of the CI record win; those of other members fill gaps.
        overrides: dict[str, Any] = {}
        for member in [gid, *members]:
            for key, val in self._records[member].get("overrides", {}).items():
                overrides.setdefault(key, val)
        self._apply_overrides({"overrides": overrides}, values, sources)

        member_info: list[Member] = []
        if len(members) > 1:
            by_record = {p.fragment.ci_id: p for p in parts}
            for member in members:
                part = by_record.get(member)
                rec = self._records[member]
                member_info.append(
                    Member(
                        record_id=member,
                        ha_device_id=part.device.id if part else None,
                        name=(
                            part.device.name_by_user or part.device.name or ""
                            if part
                            else rec.get("hostname") or rec.get("mac", "")
                        ),
                        integrations=part.domains if part else [SOURCE_ROUTER],
                        manufacturer=part.device.manufacturer
                        if part
                        else rec.get("vendor"),
                        model=part.device.model if part else None,
                        match=sorted(reasons.get(member, ())),
                    )
                )

        transport, thread_entity = radio_transport(domains, interfaces, entities)
        if transport == "thread":
            self._thread_entities[gid] = thread_entity or ""

        return ConfigurationItem(
            ci_id=gid,
            first_seen=min(self._records[m]["first_seen"] for m in members + [gid]),
            ha_device_id=first.device.id,
            ha_device_ids=[p.device.id for p in parts],
            floor=pick(lambda p: p.floor),
            labels=sorted(labels),
            integrations=domains,
            interfaces=interfaces,
            capabilities=capabilities(entities),
            disabled=all(p.device.disabled_by is not None for p in parts),
            sources=sources,
            members=member_info,
            class_reason=class_reason if sources["ci_class"] == SOURCE_GUESS else None,
            transport=transport,
            name_by_user=any(p.device.name_by_user for p in parts),
            **values,
        )

    # --- Manual identification ---------------------------------------------

    def _members(self, ci_id: str) -> list[str]:
        if ci_id not in self.cis:
            raise ValueError(f"Unknown CI {ci_id}")
        return self._group_members.get(ci_id, [ci_id])

    @callback
    def async_merge(self, ci_ids: list[str]) -> str:
        """Merge CIs into one; returns the id of the merged CI."""
        groups = [self._members(ci_id) for ci_id in dict.fromkeys(ci_ids)]
        if len(groups) < 2:
            raise ValueError("Select at least two CIs")
        if not any(m in self._member_of for g in groups for m in g):
            raise ValueError("At least one CI must be a Home Assistant device")
        for i, group in enumerate(groups):
            for other in groups[i + 1 :]:
                self._links.add(pair(group[0], other[0]))
                for a in group:
                    for b in other:
                        self._splits.discard(pair(a, b))
        self._dirty = True
        self.async_rebuild()
        first = self._member_of.get(groups[0][0], groups[0][0])
        return self._fold_into.get(first, first)

    def shown_as(self, ci_id: str) -> str:
        """The item that a stored id is part of now (merged or folded)."""
        ci_id = self._member_of.get(ci_id, ci_id)
        return self._fold_into.get(ci_id, ci_id)

    @callback
    def async_split(self, ci_id: str, record_id: str) -> None:
        """Take one source device out of a merged CI, and keep it out."""
        folded = self._folded.get(ci_id, [])
        if record_id in folded or (folded and record_id == ci_id):
            # A virtual machine or a connection's item that was folded in.
            for vm in folded if record_id == ci_id else [record_id]:
                for other in {ci_id, *self._members(ci_id)}:
                    self._links.discard(pair(vm, other))
                    self._splits.add(pair(vm, other))
            self._dirty = True
            self.async_rebuild()
            return
        members = self._members(ci_id)
        if record_id not in members or len(members) < 2:
            raise ValueError(f"{record_id} is not part of {ci_id}")
        for other in members:
            if other != record_id:
                self._links.discard(pair(record_id, other))
                self._splits.add(pair(record_id, other))
        for member in members:
            self._records[member].pop("group", None)
        if ci_id != record_id:
            self._records[record_id].pop("group", None)
            for member in members:
                if member != record_id:
                    self._records[member]["group"] = ci_id
        self._dirty = True
        self.async_rebuild()

    @callback
    def async_dismiss(self, ci_a: str, ci_b: str) -> None:
        """Mark two CIs as different devices (hides the suggestion)."""
        for a in self._members(ci_a):
            for b in self._members(ci_b):
                self._splits.add(pair(a, b))
        self._dirty = True
        self.async_rebuild()

    @callback
    def async_add_manual(
        self,
        name: str,
        ci_class: str,
        ip: str | None = None,
        mac: str | None = None,
        **fields: Any,
    ) -> str:
        """Register a device by hand (with or without IP/MAC); returns its id.

        With a MAC it behaves like a device the router found, so router and
        wifi data are added and a HA device with that MAC takes it over.
        """
        name = name.strip()
        if not name:
            raise ValueError("A name is required")
        overrides = {"name": name, "ci_class": ci_class}
        for key, val in fields.items():
            if key not in OVERRIDABLE_FIELDS:
                raise ValueError(f"Field {key} cannot be set")
            if val:
                overrides[key] = val
        data: dict[str, Any] = {"manual": True, "overrides": overrides}
        if ip:
            try:
                data["ip"] = str(ipaddress.ip_address(ip.strip()))
            except ValueError as err:
                raise ValueError(f"Invalid IP address {ip}") from err
        if mac:
            norm = normalize_mac(mac)
            if norm is None:
                raise ValueError(f"Invalid MAC address {mac}")
            known = next(
                (
                    ci.ci_id
                    for ci in self.cis.values()
                    for i in ci.interfaces
                    if i.kind == "mac" and i.address.lower() == norm
                ),
                None,
            )
            if known is not None:
                raise ValueError(f"MAC {norm} is already known: {self.cis[known].name}")
            data["mac"] = norm
        ci_id = self._new_record(dt_util.utcnow().isoformat(), **data)
        self.async_rebuild()
        return ci_id

    @callback
    def async_remove_manual(self, ci_id: str) -> None:
        """Delete a device that was added by hand."""
        record = self._records.get(ci_id)
        if record is None or not record.get("manual"):
            raise ValueError("Only devices added by hand can be removed")
        del self._records[ci_id]
        self._dirty = True
        self.async_rebuild()

    def _is_removable(self, ci: ConfigurationItem) -> bool:
        """Gone from Home Assistant and from the network, so it can be deleted.

        Items that a source still reports would come back at the next rebuild;
        items added by hand have their own command.
        """
        record = self._records.get(ci.ci_id)
        if (
            record is None
            or record.get("manual")
            or record.get("router")
            or ci.present_in_ha
            or ci.present_in_network
            or ci.connection
            or ci.online
        ):
            return False
        if "mac" in record:
            # Without an answer from the router nobody knows whether it is gone.
            if self.router is not None and self.network is None:
                return False
            return ci.online is False
        return "ha_device_id" in record

    @callback
    def async_remove_gone(self, ci_id: str) -> None:
        """Delete an item that is gone, with everything entered for it."""
        # Look again first: it may have come back since the last rebuild.
        self.async_rebuild()
        ci = self.cis.get(ci_id)
        if ci is None:
            raise ValueError(f"Unknown CI {ci_id}")
        if not ci.removable:
            raise ValueError(
                "Only items that are gone from Home Assistant and the network"
                " can be removed"
            )
        # Devices that were merged into it and are gone as well have no item
        # of their own; do not leave their records behind.
        gone = {ci_id} | {
            rid
            for rid, rec in self._records.items()
            if rec.get("group") == ci_id
            and "ha_device_id" in rec
            and "mac" not in rec
            and rid not in self.cis
            and rid not in self._member_of
        }
        for rid in gone:
            if mac := self._records[rid].get("mac"):
                # A source may go on listing it: do not bring it back for that.
                self._forgotten[mac] = dt_util.utcnow().isoformat()
            del self._records[rid]
            for kind in DOC_KINDS:
                async_remove_document(self.hass, kind, rid)
        del self.cis[ci_id]
        self._links = {p for p in self._links if not gone & set(p)}
        self._splits = {p for p in self._splits if not gone & set(p)}
        self._manual_relations = [
            r for r in self._manual_relations if not gone & {r[0], r[2]}
        ]
        self._dirty = True
        self.async_rebuild()

    def _merge_manual(self) -> None:
        """Add devices registered by hand and their fixed IP addresses."""
        for ci_id, record in self._records.items():
            if not record.get("manual"):
                continue
            ci = self.cis.get(ci_id)
            if ci is None and "mac" not in record:
                values: dict[str, Any] = {"name": ci_id, "ci_class": CLASS_UNKNOWN}
                sources: dict[str, str] = {}
                self._apply_overrides(record, values, sources)
                ci = self.cis[ci_id] = ConfigurationItem(
                    ci_id=ci_id,
                    first_seen=record["first_seen"],
                    present_in_ha=False,
                    sources=sources,
                    **values,
                )
            if ci is None:
                continue
            ci.manual = True
            if (ip := record.get("ip")) and ip not in ci.ip_addresses:
                ci.ip_addresses.insert(0, ip)
                ci.sources.setdefault("ip_addresses", SOURCE_MANUAL)

    def _merge_proxmox(self, dev_reg: dr.DeviceRegistry, now: str) -> None:
        """Stack Proxmox VE CIs: host hardware, hypervisor, guests."""
        found: list[ProxmoxDevice] = []
        for ci in self.cis.values():
            if not ci.present_in_ha or DOMAIN_PROXMOX not in ci.integrations:
                continue
            for device_id in ci.ha_device_ids:
                device = dev_reg.async_get(device_id)
                if device is None:
                    continue
                kind = proxmox_kind(set(device.identifiers), device.model)
                if kind is None:
                    continue
                host = None
                if kind == KIND_NODE:
                    for entry_id in device_entry_ids(device):
                        entry = self.hass.config_entries.async_get_entry(entry_id)
                        if entry and entry.domain == DOMAIN_PROXMOX:
                            host = entry.data.get("host")
                found.append(ProxmoxDevice(ci.ci_id, kind, device, host))
                break
        if not found:
            return

        by_device = {p.device.id: p for p in found}
        proxmox_cis = {p.ci_id for p in found}
        # Guests: the via_device link becomes "runs on" the node.
        node_ci: dict[str, str] = {}
        for p in found:
            if p.kind == KIND_NODE:
                node_ci[p.device.id] = p.ci_id
        guest_rel: dict[str, str] = {}
        for p in found:
            parent = by_device.get(p.device.via_device_id or "")
            if p.kind != KIND_NODE and parent and parent.kind == KIND_NODE:
                guest_rel[p.ci_id] = parent.ci_id
        # Some versions of the integration do not link guests to their node;
        # with a single node there is no doubt where they run.
        nodes = [p for p in found if p.kind == KIND_NODE]
        if len(nodes) == 1:
            for p in found:
                if p.kind in (KIND_VM, KIND_CONTAINER) and p.ci_id not in guest_rel:
                    guest_rel[p.ci_id] = nodes[0].ci_id
        self.relationships = [
            r
            for r in self.relationships
            if not (r.type == REL_CONNECTED_TO and guest_rel.get(r.from_ci) == r.to_ci)
        ]
        for guest, node in guest_rel.items():
            self.relationships.append(
                Relationship(guest, node, REL_RUNS_ON, SOURCE_PROXMOX)
            )

        # A node's model is a kind ("Node"), not a product: name the product,
        # so the vulnerability check looks for Proxmox VE itself.
        for p in found:
            ci = self.cis[p.ci_id]
            if (
                p.kind == KIND_NODE
                and ci.sources.get("model") != SOURCE_MANUAL
                and (is_generic_model(ci.model) or not ci.model)
            ):
                ci.model = "Proxmox VE"
                ci.manufacturer = "Proxmox Server Solutions"
                ci.sources["model"] = ci.sources["manufacturer"] = SOURCE_PROXMOX

        # The physical host under each node.
        host_cis: set[str] = set()
        for p in found:
            if p.kind != KIND_NODE:
                continue
            node = self.cis[p.ci_id]
            host_ci = next(
                (
                    ci
                    for ci in self.cis.values()
                    if ci.ci_id not in proxmox_cis
                    and host_matches(p.host, ci.ip_addresses, ci.hostname)
                ),
                None,
            )
            if host_ci is not None:
                if (
                    host_ci.ci_class == CLASS_UNKNOWN
                    and host_ci.sources.get("ci_class") != SOURCE_MANUAL
                ):
                    host_ci.ci_class = CLASS_HARDWARE
                    host_ci.sources["ci_class"] = SOURCE_PROXMOX
                # Its "connected to router" stays; it is the box on the LAN.
            else:
                record_id = next(
                    (
                        i
                        for i, r in self._records.items()
                        if r.get("proxmox_host") == p.device.id
                    ),
                    None,
                ) or self._new_record(now, proxmox_host=p.device.id)
                record = self._records[record_id]
                values: dict[str, Any] = {
                    "name": f"{node.name} (host)",
                    "ci_class": CLASS_HARDWARE,
                    "area": node.area,
                }
                sources = {key: SOURCE_PROXMOX for key, val in values.items() if val}
                self._apply_overrides(record, values, sources)
                host_ci = self.cis[record_id] = ConfigurationItem(
                    ci_id=record_id,
                    first_seen=record["first_seen"],
                    present_in_ha=False,
                    floor=node.floor,
                    ip_addresses=[p.host] if p.host else [],
                    sources=sources,
                    **values,
                )
            host_cis.add(host_ci.ci_id)
            self.relationships.append(
                Relationship(p.ci_id, host_ci.ci_id, REL_RUNS_ON, SOURCE_PROXMOX)
            )

        # What runs inside a VM or container: CIs with the same name, e.g. the
        # OMV integration's "OMV (openmediavault.lan)" runs on the VM "OMV",
        # and the router's "openmediavault" with the IP of that system's web
        # interface runs on it too. Any class
        # counts (integrations often report a server as hardware), except
        # the physical host itself.
        guests = [p for p in found if p.kind != KIND_NODE and p.ci_id in guest_rel]
        if not guests:
            return
        has_parent = {r.from_ci for r in self.relationships if r.type == REL_RUNS_ON}
        named_macs: dict[str, set[str]] = {}
        # The MACs of each guest, when a Proxmox connection tells them: then a
        # network item belongs to a guest by MAC only. An address can have
        # been another device's, so it never links two different MACs.
        guest_macs: dict[str, set[str]] = {}
        passthrough: set[str] = set()
        for p in guests:
            for guest_data in self._guests_named(self.cis[p.ci_id].name):
                guest_macs.setdefault(p.ci_id, set()).update(guest_data.macs)
                if any(dev.is_network for dev in guest_data.passthrough):
                    passthrough.add(p.ci_id)
        candidates = [
            ci
            for ci in self.cis.values()
            if ci.ci_id not in proxmox_cis
            and ci.ci_id not in host_cis
            and ci.ci_id not in has_parent
            and ci.ci_class != CLASS_FILE_SYSTEM  # "sda1 (nas)" is not the NAS
        ]
        vm_by_ip: dict[str, str] = {}
        for ci in candidates:
            for p in guests:
                guest = self.cis[p.ci_id]
                if other_machine(
                    guest_macs.get(p.ci_id, set()),
                    ci_macs(ci),
                    passthrough=p.ci_id in passthrough,
                ):
                    continue
                if same_name(guest.name, ci.name) or same_name(guest.name, ci.hostname):
                    self.relationships.append(
                        Relationship(ci.ci_id, p.ci_id, REL_RUNS_ON, SOURCE_PROXMOX)
                    )
                    has_parent.add(ci.ci_id)
                    # Its web interface address hints at which network device
                    # is this VM (the router may know it by another name).
                    for ip in [*ci.ip_addresses, url_host(ci.configuration_url)]:
                        if ip:
                            vm_by_ip.setdefault(ip, p.ci_id)
                    named_macs.setdefault(p.ci_id, set()).update(ci_macs(ci))
                    break
        at_ip: dict[str, set[str]] = {}
        for ci in candidates:
            if ci.ci_id not in has_parent and ci_macs(ci):
                for ip in ci.ip_addresses:
                    at_ip.setdefault(ip, set()).add(ci.ci_id)
        for ci in candidates:
            if ci.ci_id in has_parent:
                continue
            vm = next(
                (
                    vm_by_ip[ip]
                    for ip in ci.ip_addresses
                    if ip in vm_by_ip
                    # Two devices claim it: the address does not say which.
                    and len(at_ip.get(ip, ())) < 2
                ),
                None,
            )
            if vm is not None and not other_machine(
                guest_macs.get(vm) or named_macs.get(vm, set()),
                ci_macs(ci),
                passthrough=vm in passthrough,
            ):
                # An address is no proof: the user decides.
                self._vm_by_address.append((ci.ci_id, vm))

    @callback
    def async_add_relation(self, from_ci: str, rel_type: str, to_ci: str) -> None:
        """Add a relation by hand (e.g. a NIC passed through to a VM)."""
        if rel_type not in MANUAL_REL_TYPES:
            raise ValueError(f"Unknown relation type {rel_type}")
        if from_ci == to_ci or from_ci not in self.cis or to_ci not in self.cis:
            raise ValueError("Pick two different, existing items")
        item = [from_ci, rel_type, to_ci]
        if item not in self._manual_relations:
            self._manual_relations.append(item)
            self._dirty = True
        self.async_rebuild()

    @callback
    def async_remove_relation(self, from_ci: str, rel_type: str, to_ci: str) -> None:
        """Remove a relation that was added by hand."""
        # Merged items may each have had this relation: remove them all.
        kept = [
            r
            for r in self._manual_relations
            if r[1] != rel_type
            or self.shown_as(r[0]) != from_ci
            or self.shown_as(r[2]) != to_ci
        ]
        if len(kept) == len(self._manual_relations):
            raise ValueError("Only relations added by hand can be removed")
        self._manual_relations = kept
        self._dirty = True
        self.async_rebuild()

    def _add_manual_relations(self) -> None:
        """Relations added by hand, moved along when an item was merged.

        The stored ids stay as they were, so a split puts them back.
        """
        seen: set[tuple[str, str, str]] = set()
        for stored_from, rel_type, stored_to in self._manual_relations:
            from_ci = self._member_of.get(stored_from, stored_from)
            to_ci = self._member_of.get(stored_to, stored_to)
            key = (from_ci, rel_type, to_ci)
            if from_ci == to_ci or key in seen:
                continue
            seen.add(key)
            if from_ci in self.cis and to_ci in self.cis:
                self.relationships.append(
                    Relationship(from_ci, to_ci, rel_type, SOURCE_MANUAL)
                )

    def _categories(self, domains: Iterable[str]) -> dict[str, list[str]]:
        """What kind of integration each one says it is, in its manifest."""
        result: dict[str, list[str]] = {}
        for domain in domains:
            try:
                integration = async_get_loaded_integration(self.hass, domain)
            except Exception:  # noqa: BLE001 - not loaded: unknown
                result[domain] = []
                continue
            result[domain] = list(integration.manifest.get("categories") or [])
        return result

    def _integration_info(
        self, domains: Iterable[str]
    ) -> tuple[dict[str, str | None], dict[str, str | None]]:
        """Type and name per integration (None when it is not loaded)."""
        types: dict[str, str | None] = {}
        names: dict[str, str | None] = {}
        for domain in domains:
            try:
                integration = async_get_loaded_integration(self.hass, domain)
            except Exception:  # noqa: BLE001 - not loaded: unknown
                types[domain] = names[domain] = None
                continue
            types[domain] = integration.integration_type
            names[domain] = integration.name
        return types, names

    def _link_app_hosts(self, dev_reg: dr.DeviceRegistry, now: str) -> None:
        """Programs that HA talks to (Kodi, Plex, ...) run on a machine.

        See apphost.py. The program's CI becomes an application that runs on
        the CI at the address its integration was set up with; when no CI
        has that address, a hardware CI is made for it.
        """
        has_host = {r.from_ci for r in self.relationships if r.type == REL_RUNS_ON}
        local_ip = getattr(self.hass.config.api, "local_ip", None)
        wanted: dict[str, str] = {}  # app CI -> host address
        for ci in list(self.cis.values()):
            if (
                not ci.present_in_ha
                or not ci.ha_device_id
                or ci.ci_id in has_host
                or any(i.kind == "mac" for i in ci.interfaces)
                or "hassio" in ci.integrations
                or DOMAIN_PROXMOX in ci.integrations
            ):
                continue
            manual_class = ci.sources.get("ci_class") == SOURCE_MANUAL
            if manual_class and ci.ci_class not in (CLASS_APPLICATION, CLASS_SERVICE):
                continue
            types, names = self._integration_info(ci.integrations)
            if not (
                manual_class
                or is_software(ci.integrations, ci.manufacturer, types, names)
            ):
                continue
            host = self._app_address(dev_reg, ci)
            if not host:
                continue
            wanted[ci.ci_id] = host
            if ci.ci_class in DEVICE_CLASSES and not manual_class:
                ci.ci_class = CLASS_APPLICATION
                ci.sources["ci_class"] = SOURCE_HA
                ci.class_reason = None

        generated = {
            rec["app_host"]: rid
            for rid, rec in self._records.items()
            if "app_host" in rec
        }
        used: set[str] = set()
        for app_id, host in wanted.items():
            target = self._app_host_target(app_id, host, local_ip, generated, used, now)
            host_ci = self.cis.get(target or "")
            if host_ci is None or target == app_id:
                continue
            if (
                host_ci.ci_class == CLASS_UNKNOWN
                and host_ci.sources.get("ci_class") != SOURCE_MANUAL
            ):
                host_ci.ci_class = CLASS_HARDWARE
                host_ci.sources["ci_class"] = SOURCE_GUESS
                host_ci.class_reason = "runs_apps"
            self.relationships.append(
                Relationship(app_id, host_ci.ci_id, REL_RUNS_ON, SOURCE_HA)
            )
        # Machines made for an address that no program uses any more.
        for record_id in generated.values():
            record = self._records.get(record_id)
            if record_id not in used and record and not record.get("overrides"):
                self._records.pop(record_id)
                self.cis.pop(record_id, None)
                self._dirty = True
        # A program and the machine it runs on are not the same device.
        hosted = {
            frozenset((r.from_ci, r.to_ci))
            for r in self.relationships
            if r.type == REL_RUNS_ON and r.from_ci in wanted
        }
        self.suggestions = [
            s for s in self.suggestions if frozenset((s.ci_a, s.ci_b)) not in hosted
        ]

    def _app_address(
        self, dev_reg: dr.DeviceRegistry, ci: ConfigurationItem
    ) -> str | None:
        """The address a program's integration was set up with."""
        for device_id in ci.ha_device_ids or [ci.ha_device_id]:
            device = dev_reg.async_get(device_id or "")
            if device is None or device.via_device_id:
                continue  # e.g. a media client under its server
            for entry_id in device_entry_ids(device):
                entry = self.hass.config_entries.async_get_entry(entry_id)
                if entry and (host := entry_host(dict(entry.data))):
                    return host
        return None

    def _app_host_target(
        self,
        app_id: str,
        host: str,
        local_ip: str | None,
        generated: dict[str, str],
        used: set[str],
        now: str,
    ) -> str | None:
        """The CI of the machine at a program's address."""
        if host in LOOPBACK or host == local_ip:
            return self._ha_machine
        made = generated.get(host)
        found = find_host(
            host, {k: v for k, v in self.cis.items() if k != made}, app_id
        )
        if found is not None:
            record = self._records.get(found.ci_id)
            if made and made in self._records and record is not None:
                # The network knows the machine now: keep the edits made on
                # the item that stood in for it.
                old = self._records.pop(made)
                self._absorb_record(record, old)
                self.cis.pop(made, None)
                for key, val in old.get("overrides", {}).items():
                    if hasattr(found, key) and found.sources.get(key) != SOURCE_MANUAL:
                        setattr(found, key, val)
                        found.sources[key] = SOURCE_MANUAL
                generated.pop(host, None)
            return found.ci_id
        if not is_local(host):
            return None  # a cloud service
        record_id = made or self._new_record(now, app_host=host)
        generated[host] = record_id
        used.add(record_id)
        record = self._records[record_id]
        app = self.cis[app_id]
        values: dict[str, Any] = {
            "name": host,
            "ci_class": CLASS_HARDWARE,
            "area": app.area,
        }
        sources = {key: SOURCE_HA for key, val in values.items() if val}
        self._apply_overrides(record, values, sources)
        self.cis[record_id] = ConfigurationItem(
            ci_id=record_id,
            first_seen=record["first_seen"],
            present_in_ha=True,
            derived_from=app_id,
            floor=app.floor,
            ip_addresses=[host] if is_ip(host) else [],
            hostname=None if is_ip(host) else host,
            sources=sources,
            **values,
        )
        return record_id

    def _fold_vms(self) -> None:
        """One item per virtual machine (see vm_fold.py)."""

        def is_vm(ci: ConfigurationItem) -> bool:
            if ci.ci_class == CLASS_VIRTUAL_MACHINE:
                return True
            # An LXC container or jail is a whole system too (not Docker).
            return ci.ci_class == CLASS_CONTAINER and (
                DOMAIN_PROXMOX in ci.integrations
                or not {"pve_guest", "nas_guest"}.isdisjoint(
                    self._records.get(ci.ci_id, {})
                )
            )

        # Judged before folding, which changes the class of what stays.
        same_vm = same_vm_pairs(
            self.cis, self.relationships, is_vm=is_vm, is_machine=self._is_machine
        )
        self.relationships, self._folded = fold_virtual_machines(
            self.cis,
            self.relationships,
            is_vm=is_vm,
            kept_apart=lambda a, b: pair(a, b) in self._splits,
            preferred=[self.router_ci_id] if self.router_ci_id else [],
        )
        self._fold_into = {
            vm: system for system, vms in self._folded.items() for vm in vms
        }
        # Merging needs a Home Assistant device on at least one side.
        self._same_vm = [
            Suggestion(a, b, REASON_SAME_VM)
            for a, b in same_vm
            if any(m in self._member_of for i in (a, b) for m in self._members(i))
        ]

    def _is_machine(self, ci: ConfigurationItem) -> bool:
        """Whether an item stands for a whole system, not a program on it."""
        if ci.connection or any(i.kind == "mac" for i in ci.interfaces):
            return True
        types, names = self._integration_info(ci.integrations)
        if "service" in types.values():
            return False
        # An integration named after its product (Kodi, openmediavault) can be
        # about a program or a whole system: then name or model must say so.
        return ci.class_reason is not None or not is_software(
            ci.integrations, ci.manufacturer, types, names
        )

    def _fold_linked(self) -> None:
        """Fold items made from a connection into the HA item they were merged
        with by hand (a container that an integration reports as well)."""
        into: dict[str, str] = {}
        for link in sorted(self._links):
            for made, other in (link, link[::-1]):
                target = self._member_of.get(other)
                target = self._fold_into.get(target or "", target)
                if (
                    made in self.cis
                    and target in self.cis
                    and made != target
                    and made not in into
                    and made not in self._member_of
                    and self._from_connection(made)
                    and link not in self._splits
                ):
                    into[made] = target
        if not into:
            return
        for made_id, target_id in into.items():
            made, target = self.cis.pop(made_id), self.cis[target_id]
            absorb(target, made, REASON_MANUAL)
            for key in OVERRIDABLE_FIELDS:
                value = getattr(made, key)
                source = made.sources.get(key)
                if not value or target.sources.get(key) == SOURCE_MANUAL:
                    continue
                # What the connection says about it (class, image, version),
                # and anything the user typed on the item that goes away.
                if source == SOURCE_MANUAL or key in _TAKEN_FROM_CONNECTION:
                    setattr(target, key, value)
                    target.sources[key] = source or SOURCE_CONNECTION
            if made.container:
                target.container = made.container
            if made.run_state:
                target.online = made.online  # the engine knows best
            self._folded.setdefault(target_id, []).append(made_id)
            self._fold_into[made_id] = target_id
        self.relationships = retarget(self.relationships, into)

    def _from_connection(self, ci_id: str) -> bool:
        record = self._records.get(ci_id, {})
        return any(key in record for key in CONNECTION_RECORD_KEYS)

    def _suggest_more(self, dev_reg: dr.DeviceRegistry) -> None:
        """Merge suggestions that need network or connection data."""
        hosts: dict[str, set[str]] = {}
        only_device: dict[str, bool] = {}
        for ci in self.cis.values():
            if (
                not ci.present_in_ha
                or not ci.ha_device_id
                or any(i.kind == "mac" for i in ci.interfaces)
            ):
                continue
            found: set[str] = set()
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                device = dev_reg.async_get(device_id)
                if device is None or device.via_device_id or device.entry_type:
                    continue
                for entry_id in device_entry_ids(device):
                    entry = self.hass.config_entries.async_get_entry(entry_id)
                    if entry is None:
                        continue
                    if entry_id not in only_device:
                        devices = dr.async_entries_for_config_entry(dev_reg, entry_id)
                        only_device[entry_id] = (
                            sum(not d.via_device_id for d in devices) == 1
                        )
                    found |= configured_hosts(
                        (dict(entry.data), dict(entry.options)),
                        [str(i[1]) for i in device.identifiers],
                        only_device[entry_id],
                    )
            if found:
                hosts[ci.ci_id] = found

        def identity(ci: ConfigurationItem) -> str:
            devices = map(dev_reg.async_get, ci.ha_device_ids or [ci.ha_device_id])
            return " ".join(str(i[1]) for d in devices if d for i in d.identifiers)

        made = {ci_id for ci_id in self.cis if self._from_connection(ci_id)}
        skip = {self._ha_machine} if self._ha_machine else set()
        # The best evidence first.
        self.suggestions = [
            *self._new_suggestions(
                (
                    *self._same_vm,
                    *address_suggestions(self.cis, self.relationships, hosts, skip),
                    *(
                        Suggestion(a, vm, REASON_VM_ADDRESS)
                        for a, vm_id in self._vm_by_address
                        if a in self.cis
                        and (vm := self.shown_as(vm_id)) in self.cis
                        and a != vm
                        # A merge needs a Home Assistant device.
                        and any(
                            m in self._member_of
                            for i in (a, vm)
                            for m in self._members(i)
                        )
                    ),
                    *connection_suggestions(
                        self.cis, self.relationships, made, identity
                    ),
                    *(
                        current(self.together.suggestions, self.cis)
                        if self.together
                        else ()
                    ),
                )
            ),
            *self.suggestions,
        ]

    def _new_suggestions(self, found: Iterable[Suggestion]) -> list[Suggestion]:
        """Those not suggested yet, and not turned down by the user."""
        known = {frozenset((s.ci_a, s.ci_b)) for s in self.suggestions}
        more: list[Suggestion] = []
        for sug in found:
            key = frozenset((sug.ci_a, sug.ci_b))
            if key in known or any(
                pair(a, b) in self._splits
                for a in self._members(sug.ci_a)
                for b in self._members(sug.ci_b)
            ):
                continue
            known.add(key)
            more.append(sug)
        return more

    def _new_record(self, now: str, **data: Any) -> str:
        ci_id = f"ci_{uuid.uuid4().hex[:12]}"
        self._records[ci_id] = {"first_seen": now, **data}
        self._dirty = True
        return ci_id

    def _drop_old_private_macs(self, clients: dict[str, NetworkClient]) -> None:
        """Leave out private (random) MACs that HomeCMDB never saw online.

        Access point systems and DHCP leases go on listing addresses that a
        phone or watch used once. As items they said nothing, and came back
        each time they were cleaned up. When one is online it is added.
        Addresses of Home Assistant devices and items the user worked on stay.
        """
        if not transient_days(self.entry.options):
            return
        old = {mac for mac, c in clients.items() if is_random_mac(mac) and not c.online}
        records = {r["mac"]: i for i, r in self._records.items() if "mac" in r}
        in_ha = {
            i.address.lower()
            for ci in self.cis.values()
            if ci.ha_device_id
            for i in ci.interfaces
            if i.kind == "mac"
        }
        in_manual_relation = {c for rel in self._manual_relations for c in rel[::2]}
        for mac in old - in_ha:
            ci_id = records.get(mac)
            if ci_id is not None:
                record = self._records[ci_id]
                if (
                    record.get("last_seen")
                    or record.get("old_macs")
                    or record.get("manual")
                    or ci_id in self._member_of
                    or not self._may_forget(ci_id, record, in_manual_relation)
                ):
                    continue
                del self._records[ci_id]
                self.cis.pop(ci_id, None)
                self._dirty = True
            del clients[mac]

    def _drop_forgotten(self, clients: dict[str, NetworkClient]) -> None:
        """Leave out what the user deleted, until it is really back."""
        for mac in list(self._forgotten):
            client = clients.get(mac)
            if client is None:
                continue
            if _in_use(client):
                del self._forgotten[mac]
                self._dirty = True
            else:
                del clients[mac]

    def _merge_network(self, now: str) -> None:
        """Add router data: enrich known CIs, add devices only the router sees.

        Network-only devices are stored by MAC so they survive restarts. When
        a HA device later shows up with the same MAC, the HA CI takes over and
        manual overrides are carried across.
        """
        snapshot = self.network
        wifi = self.wifi
        neighbors = self._neighbor_sources()
        active = snapshot is not None or wifi is not None or bool(neighbors)
        clients = self._network_clients(
            snapshot, wifi, neighbors, self._neighbor_hostnames()
        )
        self._drop_old_private_macs(clients)
        self._drop_forgotten(clients)
        self._macs_in_use = {mac for mac, c in clients.items() if _in_use(c)}

        ci_by_mac: dict[str, str] = {}
        # Present HA devices first, so they win over removed ones.
        for ci in sorted(self.cis.values(), key=lambda c: not c.present_in_ha):
            if not ci.ha_device_id:
                continue
            for iface in ci.interfaces:
                if iface.kind == "mac":
                    ci_by_mac.setdefault(iface.address.lower(), ci.ci_id)
        if wifi is not None:
            # Access points are HA devices that may not list their own MAC.
            ci_by_ha_device = {
                device_id: ci.ci_id
                for ci in self.cis.values()
                if ci.present_in_ha
                for device_id in ci.ha_device_ids
            }
            net_records = {
                rec["mac"]: rid for rid, rec in self._records.items() if "mac" in rec
            }
            for mac, ap in wifi.access_points.items():
                ap_ci_id = ci_by_ha_device.get(ap.ha_device_id or "")
                if ap_ci_id is None or mac in ci_by_mac:
                    continue
                ci_by_mac[mac] = ap_ci_id
                self.cis[ap_ci_id].interfaces.append(Interface("mac", mac))
                # Remember it, so the access point keeps its MAC right after a
                # restart, before the mesh system has reported again (else
                # the router's view of it looked like a new device each time).
                if (ap_record := self._records.get(ap_ci_id)) is not None:
                    learned = ap_record.setdefault("learned_macs", [])
                    if mac not in learned:
                        learned.append(mac)
                        self._dirty = True
                # The router saw this access point under the same MAC: fold
                # that network-only item into it (exact MAC only, so several
                # access points of the same model stay apart).
                net_id = net_records.get(mac)
                target = self._records.get(ap_ci_id)
                if net_id and net_id != ap_ci_id and target is not None:
                    self._absorb_record(target, self._records.pop(net_id))
                    self.cis.pop(net_id, None)

        # The router itself. When Home Assistant has a device for it (e.g.
        # from the router's own integration), recognised by the same web
        # interface address, that CI is the router; otherwise a CI is made.
        router_ci_id: str | None = None
        self.router_ci_id = None
        if snapshot is not None:
            info = snapshot.router
            values: dict[str, Any] = {
                "name": info.name,
                "ci_class": CLASS_NETWORK_DEVICE,
                "manufacturer": info.manufacturer,
                "model": info.model,
                "firmware": info.firmware,
                "configuration_url": info.configuration_url,
            }
            router_record_id = next(
                (i for i, r in self._records.items() if r.get("router")), None
            )
            ha_router = self._ha_ci_for_url(info.configuration_url)
            if ha_router is not None:
                router_ci_id = ha_router.ci_id
                for key, val in values.items():
                    if val and not getattr(ha_router, key):
                        setattr(ha_router, key, val)
                        ha_router.sources.setdefault(key, SOURCE_ROUTER)
                ha_router.present_in_network = True
                ha_router.online = True
                ha_router.last_seen = now
                target = self._records.get(router_ci_id)
                if router_record_id and target is not None:
                    # Keep the history and edits of the item made before.
                    self._absorb_record(target, self._records.pop(router_record_id))
                    self.cis.pop(router_record_id, None)
            else:
                router_ci_id = router_record_id or self._new_record(now, router=True)
                record = self._records[router_ci_id]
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

        self.router_ci_id = router_ci_id
        if snapshot is not None and router_ci_id in self.cis:
            router_ci = self.cis[router_ci_id]
            router_ci.wan = dict(snapshot.router.wan or {})
            router_ci.pending_updates = [
                u for u in router_ci.pending_updates if u.get("source") != "router"
            ]
            if snapshot.router.update_available:
                router_ci.pending_updates.append(
                    {
                        "source": "router",
                        "title": f"{snapshot.router.model or snapshot.router.name} firmware",
                        "installed": snapshot.router.firmware,
                        "latest": None,
                    }
                )
        if snapshot is not None and router_ci_id is not None:
            self._fold_router_interfaces(snapshot, clients, ci_by_mac, router_ci_id)
        # Network-only devices, from the snapshot and from earlier runs.
        ci_by_record_mac = {
            rec["mac"]: ci_id for ci_id, rec in self._records.items() if "mac" in rec
        }
        for mac in clients.keys() - ci_by_mac.keys():
            if mac not in ci_by_record_mac:
                ci_by_record_mac[mac] = self._new_record(now, mac=mac)
        if self.entry.options.get(CONF_FOLLOW_RANDOM_MAC, True):
            self._follow_rotating_macs(clients, ci_by_record_mac)

        for mac, ci_id in ci_by_record_mac.items():
            if self._member_of.get(ci_id, ci_id) != ci_id:
                continue  # merged into a HA device CI by the user
            record = self._records[ci_id]
            client = clients.get(mac)
            if client is not None:
                for key in ("hostname", "vendor"):
                    val = getattr(client, key)
                    if val and record.get(key) != val:
                        record[key] = val
                        self._dirty = True
            guess = guess_class(
                hostname=record.get("hostname"), vendor=record.get("vendor"), mac=mac
            )
            values = {
                "name": record.get("hostname")
                or (f"{record['vendor']} {mac}" if record.get("vendor") else mac),
                "ci_class": guess.ci_class if guess else CLASS_UNKNOWN,
                "manufacturer": record.get("vendor"),
            }
            sources = {key: SOURCE_ROUTER for key, val in values.items() if val}
            if guess:
                sources["ci_class"] = SOURCE_GUESS
            self._apply_overrides(record, values, sources)
            self.cis[ci_id] = ConfigurationItem(
                ci_id=ci_id,
                first_seen=record["first_seen"],
                present_in_ha=False,
                interfaces=[Interface("mac", mac)],
                previous_macs=list(record.get("old_macs", [])),
                hostname=record.get("hostname"),
                last_seen=record.get("last_seen"),
                online=False if active else None,
                sources=sources,
                class_reason=guess.reason
                if guess and sources["ci_class"] == SOURCE_GUESS
                else None,
                **values,
            )
            ci_by_mac[mac] = ci_id

        if not active:
            return
        self._main_aps: set[str] = set()
        if wifi is not None:
            self._merge_wifi(wifi, ci_by_mac)

        # Enrich every CI the router knows with network data.
        has_parent = {r.from_ci for r in self.relationships}
        for mac, client in clients.items():
            ci = self.cis[ci_by_mac[mac]]
            first_sighting = not ci.present_in_network
            ci.present_in_network = True
            # Upstream only while every sighting is upstream (a home device
            # seen on the LAN and also via a second source stays home).
            ci.upstream = client.upstream and (first_sighting or ci.upstream)
            for ip in client.ips:
                if ip not in ci.ip_addresses:
                    ci.ip_addresses.append(ip)
            ci.hostname = ci.hostname or client.hostname
            if client.interface and not client.own:
                ci.network_segment = client.interface
            if client.ips:
                ci.sources.setdefault(
                    "ip_addresses",
                    SOURCE_ROUTER if snapshot is not None else SOURCE_WIFI,
                )
            if client.online:
                ci.online = True
                ci.last_seen = now
                self._records[ci.ci_id]["last_seen"] = now
            elif ci.online is not True:
                ci.online = False
                ci.last_seen = self._records[ci.ci_id].get("last_seen")
            if router_ci_id and ci.ci_id not in has_parent and ci.ci_id != router_ci_id:
                self.relationships.append(
                    Relationship(
                        ci.ci_id, router_ci_id, REL_CONNECTED_TO, SOURCE_ROUTER
                    )
                )
                has_parent.add(ci.ci_id)
        self._settle_addresses(clients, snapshot, ci_by_mac, now)
        # The main mesh node hangs off the router, also when the router
        # lists it under another MAC than the mesh system reports.
        for ci_id in self._main_aps:
            if router_ci_id and ci_id not in has_parent and ci_id != router_ci_id:
                self.relationships.append(
                    Relationship(ci_id, router_ci_id, REL_CONNECTED_TO, SOURCE_WIFI)
                )
                has_parent.add(ci_id)
        # HA devices with a MAC that the router does not list are offline.
        for ci in self.cis.values():
            if ci.online is None and any(i.kind == "mac" for i in ci.interfaces):
                ci.online = False
                ci.last_seen = self._records.get(ci.ci_id, {}).get("last_seen")

    def _settle_addresses(
        self,
        clients: dict[str, NetworkClient],
        snapshot: NetworkSnapshot | None,
        ci_by_mac: dict[str, str],
        now: str,
    ) -> None:
        """Give each address to the device that has it now.

        Everything that matches by address then finds the right one. Items
        that had it before keep it as "used before" (stored, so also when the
        router no longer lists it for them).
        """
        shared = shared_addresses(clients, snapshot.clients if snapshot else None)
        for ip, use in shared.items():
            holders = {ci_by_mac[m] for m in use.current}
            former = [m for m in use.former if ci_by_mac[m] not in holders]
            if not former and not (use.disputed and len(holders) > 1):
                continue
            self.reassigned_addresses.append(
                {
                    "ip": ip,
                    "current": [(m, ci_by_mac[m]) for m in use.current],
                    "former": [(m, ci_by_mac[m]) for m in former],
                    "leased": use.leased,
                }
            )
            for ci_id in {ci_by_mac[m] for m in former}:
                ci = self.cis[ci_id]
                ci.ip_addresses = [a for a in ci.ip_addresses if a != ip]
                self._note_former(ci_id, ip, now)

        # Who uses an address, and what each item used when last online.
        users: dict[str, list[tuple[str, str]]] = {}
        for mac, client in clients.items():
            if client.upstream:
                continue
            for ip in live_ips(client):
                if is_ipv4(ip):
                    users.setdefault(ip, []).append((mac, ci_by_mac[mac]))
        used: dict[str, set[str]] = {}
        for ip, macs_on_ip in users.items():
            for _mac, ci_id in macs_on_ip:
                used.setdefault(ci_id, set()).add(ip)
        for ci_id, ips in used.items():
            if self._records[ci_id].get("last_ips") != sorted(ips):
                self._records[ci_id]["last_ips"] = sorted(ips)
                self._dirty = True
        notice_after = (
            dt_util.utcnow() - timedelta(days=REUSE_NOTICE_DAYS)
        ).isoformat()
        listed = {u["ip"] for u in self.reassigned_addresses}
        for ci_id, ci in self.cis.items():
            record = self._records.get(ci_id)
            if record is None:
                continue
            if not ci.online:
                for ip in record.get("last_ips", []):
                    if ip not in ci.ip_addresses and any(
                        c != ci_id for _, c in users.get(ip, ())
                    ):
                        self._note_former(ci_id, ip, now)
            before = record.get("former_ips", {})
            for ip in [i for i in before if i in ci.ip_addresses]:
                del before[ip]
                self._dirty = True
            ci.former_ip_addresses = sorted(before, key=_ip_sort_key)
            macs = sorted(ci_macs(ci))
            # The router no longer lists it here. A device that has another
            # address by now simply moved, and a private MAC is seldom back.
            if any(is_ipv4(i) for i in ci.ip_addresses) or all(
                is_random_mac(m) for m in macs
            ):
                continue
            for ip, since in before.items():
                current = [(m, c) for m, c in users.get(ip, ()) if c != ci_id]
                if current and ip not in listed and since > notice_after:
                    self.reassigned_addresses.append(
                        {
                            "ip": ip,
                            "current": current,
                            "former": [(m, ci_id) for m in macs],
                            "leased": None,
                        }
                    )

    def _note_former(self, ci_id: str, ip: str, now: str) -> None:
        """Remember that an item had this address before."""
        former = self._records[ci_id].setdefault("former_ips", {})
        if ip not in former:
            former[ip] = now
            for old in sorted(former, key=former.get)[:-MAX_FORMER_IPS]:
                del former[old]
            self._dirty = True

    def _follow_rotating_macs(
        self, clients: dict[str, NetworkClient], ci_by_record_mac: dict[str, str]
    ) -> None:
        """One item for a device that keeps changing its private MAC.

        Phones, tablets and some laptops pick a new random (locally
        administered) MAC now and then, and each one looked like a new
        device. Network-only items with such a MAC and the same, specific
        host name are folded into the oldest one (its id, own values and
        history stay); it takes the newest MAC and keeps the old ones in
        ``old_macs``. Items the user merged, split or related are left alone.
        """
        protected = {c for link in self._links | self._splits for c in link}
        protected |= {c for rel in self._manual_relations for c in rel[::2]}
        groups: dict[str, list[str]] = {}
        for mac, rid in ci_by_record_mac.items():
            record = self._records.get(rid)
            if (
                record is None
                or not is_random_mac(mac)
                or rid in protected
                or rid in self._member_of
                or rid in self._group_members
                or record.get("manual")
                or record.get("router")
            ):
                continue
            client = clients.get(mac)
            key = host_key(
                (client.hostname if client else None) or record.get("hostname")
            )
            if key:
                groups.setdefault(key, []).append(rid)
        for rids in groups.values():
            if len(rids) < 2:
                continue

            def rank(rid: str) -> tuple[bool, str, str]:
                rec = self._records[rid]
                client = clients.get(rec["mac"])
                return (
                    bool(client and client.online),
                    rec.get("last_seen") or "",
                    rec["first_seen"],
                )

            current = self._records[max(rids, key=rank)]["mac"]
            rids.sort(key=lambda r: self._records[r]["first_seen"])
            keep = rids[0]
            target = self._records[keep]
            old: list[str] = list(target.get("old_macs", []))
            last_seen = [target.get("last_seen") or ""]
            for rid in rids[1:]:
                record = self._records.pop(rid)
                self.cis.pop(rid, None)
                old += [*record.get("old_macs", []), record["mac"]]
                last_seen.append(record.get("last_seen") or "")
                self._absorb_record(target, record)
                for key in ("hostname", "vendor"):
                    if record.get(key) and not target.get(key):
                        target[key] = record[key]
            old.append(target["mac"])
            for rid in rids:
                for mac, owner in list(ci_by_record_mac.items()):
                    if owner == rid:
                        del ci_by_record_mac[mac]
            target["mac"] = current
            target["old_macs"] = list(dict.fromkeys(m for m in old if m != current))[
                -MAX_OLD_MACS:
            ]
            if max(last_seen):
                target["last_seen"] = max(last_seen)
            ci_by_record_mac[current] = keep
            self._dirty = True
            _LOGGER.debug(
                "Folded %d items with a rotating MAC into %s", len(rids) - 1, keep
            )

    def _fold_router_interfaces(
        self,
        snapshot: NetworkSnapshot,
        clients: dict[str, NetworkClient],
        ci_by_mac: dict[str, str],
        router_ci_id: str,
    ) -> None:
        """The router's own network cards belong to the router CI.

        Own = what the router marks as its own (permanent ARP entry), or the
        address of its web interface. A network card with a MAC next to an
        own one (same prefix, last byte at most NEAR_MAC_DISTANCE apart),
        that no DHCP lease mentions, is one more port of the same router
        (multi-port cards have consecutive MACs; a device of the same brand
        bought together would have a lease).
        """
        host = url_host(snapshot.router.configuration_url)
        own = {
            mac
            for mac, c in clients.items()
            if mac not in ci_by_mac and (c.own or (host and host in c.ips))
        }
        if not own:
            return
        for mac, client in clients.items():
            if mac in own or mac in ci_by_mac or "dhcp" in client.seen_in:
                continue
            if any(_near_mac(mac, o) for o in own):
                own.add(mac)
        router = self.cis[router_ci_id]
        target = self._records.get(router_ci_id)
        net_records = {
            rec["mac"]: rid for rid, rec in self._records.items() if "mac" in rec
        }
        for mac in sorted(own):
            ci_by_mac[mac] = router_ci_id
            if not any(i.kind == "mac" and i.address == mac for i in router.interfaces):
                router.interfaces.append(Interface("mac", mac))
            net_id = net_records.get(mac)
            if net_id and net_id != router_ci_id and target is not None:
                # It was a separate item before: keep its history and edits.
                self._absorb_record(target, self._records.pop(net_id))
                self.cis.pop(net_id, None)

    @staticmethod
    def _network_clients(
        snapshot: NetworkSnapshot | None,
        wifi: WifiSnapshot | None,
        neighbors: list[dict[str, NetworkClient]] | None = None,
        hostnames: dict[str, str] | None = None,
    ) -> dict[str, NetworkClient]:
        """Router, wifi and neighbour clients per MAC (router data first).

        Neighbour sources (a DNS server's network table) add addresses, also
        IPv6. Whether a device is online they only decide when there is no
        router: the router's ARP table is the better judge.
        """
        clients = {
            mac: replace(
                c,
                ips=list(c.ips),
                seen_in=list(c.seen_in),
                leases=dict(c.leases),
                reserved_ips=list(c.reserved_ips),
                active_ips=None if c.active_ips is None else list(c.active_ips),
            )
            for mac, c in (snapshot.clients if snapshot else {}).items()
        }
        for mac, wc in (wifi.clients if wifi else {}).items():
            client = clients.setdefault(mac, NetworkClient(mac=mac))
            client.merge(ip=wc.ip, hostname=wc.name, online=wc.online, seen_in="wifi")
        for source in neighbors or []:
            for mac, nc in source.items():
                client = clients.setdefault(mac, NetworkClient(mac=mac))
                for ip in nc.ips:
                    client.merge(
                        ip=ip,
                        hostname=nc.hostname,
                        vendor=nc.vendor,
                        online=snapshot is None and ip in (nc.active_ips or []),
                        seen_in=nc.seen_in[0] if nc.seen_in else "neighbors",
                    )
        for client in clients.values():
            client.ips.sort(key=_ip_sort_key)
            if not client.hostname and hostnames:
                client.hostname = next(
                    (hostnames[ip] for ip in client.ips if ip in hostnames), None
                )
        return clients

    def _neighbor_sources(self) -> list[dict[str, NetworkClient]]:
        """Clients of connections that list neighbours (e.g. Pi-hole)."""
        return [
            data.clients
            for _conn_id, coordinator in sorted(self.connections.items())
            if (data := coordinator.data) is not None
            and data.kind == KIND_NEIGHBORS
            # A DNS server that is not the DHCP server may know no devices;
            # it then says nothing about who is online either.
            and data.clients
        ]

    def _neighbor_hostnames(self) -> dict[str, str]:
        """Host names per address that connections know (e.g. AdGuard Home)."""
        names: dict[str, str] = {}
        for _conn_id, coordinator in sorted(self.connections.items()):
            if (data := coordinator.data) is not None:
                names = {**data.hostnames, **names}
        return names

    def _merge_wifi(self, wifi: WifiSnapshot, ci_by_mac: dict[str, str]) -> None:
        """Add access point, band and network to CIs; link them to their AP.

        The access point system knows the current uplink better than HA's
        static via_device or the router, so its relation replaces those.
        """
        ap_ci = {mac: ci_by_mac[mac] for mac in wifi.access_points if mac in ci_by_mac}
        parent: dict[str, str] = {}
        for mac, ap in wifi.access_points.items():
            if (ci_id := ap_ci.get(mac)) is None:
                continue
            ci = self.cis[ci_id]
            if "wifi_access_point" not in ci.capabilities:
                ci.capabilities = sorted([*ci.capabilities, "wifi_access_point"])
            uplink = None if ap.main else ap_ci.get(ap.uplink_mac or "")
            if uplink and uplink != ci_id:
                parent[ci_id] = uplink
                ci.access_point = uplink
        for mac, client in wifi.clients.items():
            if (ci_id := ci_by_mac.get(mac)) is None or ci_id not in self.cis:
                continue
            ci = self.cis[ci_id]
            ci.connection_type = client.connection_type
            ci.wifi_band = client.band
            ci.wifi_network = client.network
            ap_id = ap_ci.get(client.access_point_mac or "")
            if ap_id and ap_id != ci_id:
                ci.access_point = ap_id
                ci.sources["access_point"] = SOURCE_WIFI
                parent[ci_id] = ap_id
        # A satellite without a known uplink still belongs to the mesh.
        mains = {
            ap_ci[m] for m, ap in wifi.access_points.items() if ap.main and m in ap_ci
        }
        self._main_aps = mains
        if len(mains) == 1:
            main = next(iter(mains))
            for mac, ap in wifi.access_points.items():
                ci_id = ap_ci.get(mac)
                if ci_id and ci_id != main and not ap.main and ci_id not in parent:
                    parent[ci_id] = main
                    self.cis[ci_id].access_point = main
        if not parent:
            return
        self.relationships = [
            r
            for r in self.relationships
            if not (r.type == REL_CONNECTED_TO and r.from_ci in parent)
        ]
        self.relationships += [
            Relationship(child, ap_id, REL_CONNECTED_TO, SOURCE_WIFI)
            for child, ap_id in parent.items()
        ]

    def _link_extra_interfaces(self) -> None:
        """A second network card the router lists as its own device.

        Two network-only items with nearly the same MAC whose hostnames are
        "name" and "name-<something>" (e.g. "nas" and "nas-wifi") are one
        machine: the second becomes part of the first. Both clues are needed;
        consecutive MACs alone also happen for devices bought together.
        """
        by_prefix: dict[str, list[tuple[int, ConfigurationItem]]] = {}
        for ci in self.cis.values():
            if ci.ha_device_id or not ci.hostname:
                continue
            for iface in ci.interfaces:
                if iface.kind == "mac" and len(mac := iface.address.lower()) == 17:
                    try:
                        last = int(mac[-2:], 16)
                    except ValueError:
                        continue
                    by_prefix.setdefault(mac[:-3], []).append((last, ci))
        for bucket in by_prefix.values():
            for last_a, a in bucket:
                for last_b, b in bucket:
                    if (
                        a is not b
                        and 0 < abs(last_a - last_b) <= NEAR_MAC_DISTANCE
                        and b.hostname.lower().startswith(f"{a.hostname.lower()}-")
                    ):
                        # Its own link (e.g. to an access point) stays true.
                        self.relationships.append(
                            Relationship(b.ci_id, a.ci_id, REL_PART_OF, SOURCE_ROUTER)
                        )

    def _link_thread(self, now: str) -> None:
        """Wifi/ethernet from the access point data; Thread devices in a mesh.

        Thread devices have no IP address on the LAN, so the router never
        sees them. Each Thread network becomes a CI of its own (by network
        name), the devices connect to it and it connects to the border
        router(s) when Home Assistant knows them. Generic: any integration
        that reports Thread diagnostics (Matter does) takes part.
        """
        for ci in self.cis.values():
            if ci.transport is None and ci.connection_type in ("wired", "wireless"):
                ci.transport = "ethernet" if ci.connection_type == "wired" else "wifi"
        if not self._thread_entities:
            return
        border_routers = [
            ci.ci_id
            for ci in self.cis.values()
            if ci.present_in_ha
            and any(d in THREAD_BORDER_ROUTER_DOMAINS for d in ci.integrations)
        ]
        has_parent = {r.from_ci for r in self.relationships}
        net_ids = {
            rec["thread_network"]: rid
            for rid, rec in self._records.items()
            if "thread_network" in rec
        }
        for ci_id, entity_id in self._thread_entities.items():
            ci = self.cis.get(ci_id)
            if ci is None or ci.stale:
                continue
            state = self.hass.states.get(entity_id) if entity_id else None
            name = (
                state.state
                if state and state.state not in ("unknown", "unavailable", "")
                else "Thread"
            )
            net_id = net_ids.get(name)
            if net_id is None:
                net_id = net_ids[name] = self._new_record(now, thread_network=name)
            if net_id not in self.cis:
                record = self._records[net_id]
                values: dict[str, Any] = {
                    "name": f"Thread: {name}" if name != "Thread" else "Thread",
                    "ci_class": CLASS_NETWORK_DEVICE,
                }
                sources: dict[str, str] = {}
                self._apply_overrides(record, values, sources)
                self.cis[net_id] = ConfigurationItem(
                    ci_id=net_id,
                    first_seen=record["first_seen"],
                    present_in_ha=False,
                    transport="thread",
                    sources=sources,
                    **values,
                )
                for br in border_routers:
                    self.relationships.append(
                        Relationship(net_id, br, REL_CONNECTED_TO, SOURCE_HA)
                    )
            if ci_id not in has_parent:
                self.relationships.append(
                    Relationship(ci_id, net_id, REL_CONNECTED_TO, SOURCE_HA)
                )
                has_parent.add(ci_id)

    def _merge_energy(self, dev_reg: dr.DeviceRegistry, now: str) -> None:
        """Energy roles, the smart meter behind a P1 reader, M-Bus meters.

        Generic (see energy.py): the role comes from names, models and
        entity data of any integration. A reader that reports the meter's
        model, id or DSMR version (HomeWizard P1, SlimmeLezer, DSMR Reader,
        ...) gets the meter as a CI of its own when Home Assistant has no
        device for it, and *reads* it. Gas, water and heat meters talk to
        the electricity meter (M-Bus) and hang off it. Home batteries: see
        _link_batteries.
        """
        if not self.entry.options.get(CONF_ENERGY_ENABLED, True):
            return
        ent_reg = er.async_get(self.hass)
        roles: dict[str, str] = {}
        facts_of: dict[str, Any] = {}
        entries_of: dict[str, set[str]] = {}
        batteries: dict[str, BatteryFacts] = {}
        for ci in list(self.cis.values()):
            if not ci.ha_device_ids or not ci.present_in_ha:
                continue
            entities: list[er.RegistryEntry] = []
            entry_ids: set[str] = set()
            for device_id in ci.ha_device_ids:
                entities += er.async_entries_for_device(
                    ent_reg, device_id, include_disabled_entities=True
                )
                if device := dev_reg.async_get(device_id):
                    entry_ids.update(device_entry_ids(device))
            entries_of[ci.ci_id] = entry_ids
            battery_entities = [self._battery_entity(e) for e in entities]
            battery = (
                None
                if ci.ci_class in NO_BATTERY_CLASSES
                else read_battery(ci.integrations, battery_entities)
            )
            hints = DeviceHints(
                integrations=ci.integrations,
                name=ci.name,
                manufacturer=ci.manufacturer,
                model=ci.model,
                service=ci.ci_class == CLASS_SERVICE,
                has_mac=any(i.kind == "mac" for i in ci.interfaces),
                translation_keys={k for e in entities if (k := _entity_key(e))},
                sensor_classes={
                    (
                        e.device_class or e.original_device_class,
                        (e.capabilities or {}).get("state_class"),
                    )
                    for e in entities
                    if e.domain == "sensor"
                },
                entity_domains={e.domain for e in entities},
                battery=battery,
                ups=(
                    None
                    if ci.ci_class in NO_BATTERY_CLASSES
                    else read_ups(ci.integrations, battery_entities)
                ),
            )
            # A car charges and has a battery, but is no charger or battery.
            role = None if ci.ci_class == CLASS_VEHICLE else detect_role(hints)
            states = {
                _entity_key(e): state.state
                for e in entities
                if _entity_key(e) in METER_INFO_KEYS
                and (state := self.hass.states.get(e.entity_id)) is not None
                and state.state not in ("unknown", "unavailable", "")
            }
            if states:
                facts_of[ci.ci_id] = meter_facts(states)
            if role is None:
                continue
            roles[ci.ci_id] = role
            if hints.ups is not None and role == ROLE_UPS:
                ci.energy.update(hints.ups.as_info())
            if battery is None and role == ROLE_BATTERY:
                battery = read_battery(ci.integrations, battery_entities, sure=True)
            if battery is not None:
                batteries[ci.ci_id] = battery
            self._set_energy_role(ci, role)
            if role in MBUS_METER_ROLES or role == ROLE_ELECTRICITY_METER:
                self._fix_meter_identity(ci, dev_reg)

        parent_of: dict[str, str] = {}
        for rel in self.relationships:
            if rel.type == REL_CONNECTED_TO:
                parent_of.setdefault(rel.from_ci, rel.to_ci)

        # Inverters that hang off a solar gateway are micro inverters.
        for ci_id, role in roles.items():
            if role == ROLE_SOLAR_INVERTER and roles.get(parent_of.get(ci_id, "")) == (
                ROLE_SOLAR_GATEWAY
            ):
                roles[ci_id] = ROLE_MICRO_INVERTER
                self.cis[ci_id].energy_role = ROLE_MICRO_INVERTER

        # A meter reported through a reader integration is not made by the
        # reader's maker ("HomeWizard" on a gas meter).
        for ci_id, role in roles.items():
            parent = self.cis.get(parent_of.get(ci_id, ""))
            ci = self.cis[ci_id]
            if (
                role in MBUS_METER_ROLES | {ROLE_ELECTRICITY_METER}
                and parent is not None
                and parent.manufacturer
                and ci.manufacturer == parent.manufacturer
            ):
                for key in ("manufacturer", "model"):
                    if ci.sources.get(key) != SOURCE_MANUAL:
                        setattr(ci, key, None)
                        ci.sources.pop(key, None)

        # The electricity meter of each reader: a CI of its own, or derived.
        meter_of_reader: dict[str, str] = {}
        children: dict[str, list[str]] = {}
        for child, parent in parent_of.items():
            children.setdefault(parent, []).append(child)
        meter_ids = {
            rec["energy_meter"]: rid
            for rid, rec in self._records.items()
            if "energy_meter" in rec
        }
        for reader_id, facts in facts_of.items():
            reader = self.cis[reader_id]
            if roles.get(reader_id) == ROLE_ELECTRICITY_METER:
                # The meter device itself reports these facts.
                self._apply_meter_facts(reader, facts)
                continue
            if roles.get(reader_id) not in READER_ROLES and reader.ci_class != (
                CLASS_SERVICE
            ):
                continue
            own = next(
                (
                    c
                    for c, r in roles.items()
                    if r == ROLE_ELECTRICITY_METER
                    and (
                        parent_of.get(c) == reader_id
                        or entries_of.get(c, set()) & entries_of.get(reader_id, set())
                    )
                ),
                None,
            )
            if own is not None:
                self._apply_meter_facts(self.cis[own], facts)
                meter_of_reader[reader_id] = own
                continue
            meter_id = meter_ids.get(reader_id)
            if meter_id is None:
                meter_id = meter_ids[reader_id] = self._new_record(
                    now, energy_meter=reader_id
                )
            record = self._records[meter_id]
            values: dict[str, Any] = {
                "name": self._meter_name(),
                "ci_class": CLASS_ENERGY_DEVICE,
                "manufacturer": facts.manufacturer,
                "model": facts.model,
                "serial_number": facts.equipment_id,
                "area": reader.area,
            }
            sources = {k: SOURCE_ENERGY for k, v in values.items() if v}
            self._apply_overrides(record, values, sources)
            self.cis[meter_id] = ConfigurationItem(
                ci_id=meter_id,
                first_seen=record["first_seen"],
                floor=reader.floor,
                present_in_ha=True,
                energy_role=ROLE_ELECTRICITY_METER,
                energy=facts.as_info(),
                derived_from=reader_id,
                integrations=list(reader.integrations),
                transport="p1" if roles.get(reader_id) != ROLE_METER_READER else None,
                sources=sources,
                **values,
            )
            roles[meter_id] = ROLE_ELECTRICITY_METER
            entries_of[meter_id] = entries_of.get(reader_id, set())
            meter_of_reader[reader_id] = meter_id
        for reader_id, meter_id in meter_of_reader.items():
            self.relationships.append(
                Relationship(reader_id, meter_id, REL_READS, SOURCE_ENERGY)
            )

        # A meter read by the DSMR integration hangs on a cable: USB in the
        # Home Assistant machine, or a ser2net / P1-to-network bridge.
        for ci_id, role in list(roles.items()):
            if role != ROLE_ELECTRICITY_METER or ci_id in meter_of_reader.values():
                continue
            reader = self._serial_reader(entries_of.get(ci_id, set()))
            if reader is None:
                continue
            reader_ci, how = reader
            self.cis[ci_id].energy.setdefault("p1_connection", how)
            if self.cis[ci_id].transport is None:
                self.cis[ci_id].transport = "p1"
            if reader_ci and reader_ci != ci_id:
                self.relationships.append(
                    Relationship(reader_ci, ci_id, REL_READS, SOURCE_ENERGY)
                )

        # Known meter types by meter code; DSMR version of the integration.
        for ci_id, role in roles.items():
            if role in MBUS_METER_ROLES or role == ROLE_ELECTRICITY_METER:
                self._enrich_meter(self.cis[ci_id], role, entries_of.get(ci_id, set()))

        # Gas, water and heat meters talk to the electricity meter (M-Bus).
        for ci_id, role in roles.items():
            if role not in MBUS_METER_ROLES:
                continue
            parent = parent_of.get(ci_id)
            meter = meter_of_reader.get(parent or "") or next(
                (
                    c
                    for c, r in roles.items()
                    if r == ROLE_ELECTRICITY_METER
                    and entries_of.get(c, set()) & entries_of.get(ci_id, set())
                ),
                None,
            )
            if meter is None or meter == ci_id:
                continue
            self.relationships = [
                r
                for r in self.relationships
                if not (r.type == REL_CONNECTED_TO and r.from_ci == ci_id)
            ]
            self.relationships.append(
                Relationship(ci_id, meter, REL_CONNECTED_TO, SOURCE_ENERGY)
            )
            if self.cis[ci_id].transport is None:
                self.cis[ci_id].transport = "mbus"

        self._link_batteries(now, roles, batteries, entries_of, parent_of)

    def _battery_entity(self, entry: er.RegistryEntry) -> BatteryEntity:
        """What home_battery.py needs to know of one entity."""
        state = self.hass.states.get(entry.entity_id)
        unit = state.attributes.get("unit_of_measurement") if state else None
        return BatteryEntity(
            domain=entry.domain,
            key=make_key(entry.translation_key, entry.original_name, entry.unique_id),
            device_class=entry.device_class or entry.original_device_class,
            unit=unit or entry.unit_of_measurement,
            state=state.state if state else None,
        )

    def _link_batteries(
        self,
        now: str,
        roles: dict[str, str],
        batteries: dict[str, BatteryFacts],
        entries_of: dict[str, set[str]],
        parent_of: dict[str, str],
    ) -> None:
        """Home batteries: facts, those in an inverter, and what they hang on.

        * A battery other batteries hang on is their gateway (or hub).
        * An inverter that reports storage, without a battery device of its
          own, gets the battery as a CI derived from it.
        * A battery is connected to its inverter or gateway, and the outermost
          of these to the smart meter, when there is exactly one.
        """
        found = [c for c, role in roles.items() if role == ROLE_BATTERY]
        for ci_id in found:
            if parent_of.get(ci_id) in found:
                roles[parent_of[ci_id]] = ROLE_BATTERY_GATEWAY
                self.cis[parent_of[ci_id]].energy_role = ROLE_BATTERY_GATEWAY
        for ci_id in found:
            if (facts := batteries.get(ci_id)) is not None:
                self._apply_battery_facts(self.cis[ci_id], facts)

        # Batteries without a known parent, next to the one inverter or
        # gateway of the same integration entry. Only for integrations of one
        # installation: over MQTT or Tuya unrelated devices share an entry.
        def site(ci_id: str) -> set[str]:
            return {
                entry_id
                for entry_id in entries_of.get(ci_id, set())
                if (entry := self.hass.config_entries.async_get_entry(entry_id))
                and (
                    entry.domain in SOLAR_INTEGRATIONS
                    or entry.domain.startswith(BATTERY_INTEGRATION_PREFIXES)
                )
            }

        hubs = (ROLE_SOLAR_INVERTER, ROLE_SOLAR_GATEWAY, ROLE_BATTERY_GATEWAY)
        inside: set[str] = set()  # inverters whose battery is known already
        root_of: dict[str, str] = {}
        for ci_id in found:
            if roles[ci_id] != ROLE_BATTERY:
                continue
            hub = parent_of.get(ci_id)
            if roles.get(hub or "") not in hubs:
                near = [
                    c
                    for c, role in roles.items()
                    if role in hubs and site(c) & site(ci_id)
                ]
                # A gateway goes before the inverters behind it.
                near = [c for c in near if roles[c] != ROLE_SOLAR_INVERTER] or near
                hub = near[0] if len(near) == 1 else None
                if hub is None:
                    # Which of several inverters is not known: do not make
                    # the same battery again from their data.
                    inside.update(near)
                else:
                    self._connect(ci_id, hub)
            if hub is not None:
                inside.add(hub)
            root_of[ci_id] = hub or ci_id

        records = {
            rec["home_battery"]: rid
            for rid, rec in self._records.items()
            if "home_battery" in rec
        }
        for ci_id, facts in batteries.items():
            if roles[ci_id] not in (ROLE_SOLAR_INVERTER, ROLE_SOLAR_GATEWAY):
                continue
            if ci_id in inside:
                continue
            made = records.get(ci_id)
            # Once seen, a battery stays while the inverter sleeps.
            if not facts.in_use and (made is None or facts.soc is not None):
                continue
            battery_id = made or self._new_record(now, home_battery=ci_id)
            self._add_derived_battery(battery_id, self.cis[ci_id], facts)
            roles[battery_id] = ROLE_BATTERY
            self._connect(battery_id, ci_id)
            root_of[battery_id] = ci_id

        meters = [c for c, role in roles.items() if role == ROLE_ELECTRICITY_METER]
        if len(meters) != 1:
            return
        for root in sorted(set(root_of.values())):
            # An inverter behind a gateway: the gateway is the outermost.
            above = parent_of.get(root, "")
            if roles.get(above) in hubs:
                root = above
            self._connect(root, meters[0])

    def _connect(self, from_ci: str, to_ci: str) -> None:
        """Add a "connected to" relation, unless there is one."""
        if from_ci == to_ci or any(
            r.type == REL_CONNECTED_TO and r.from_ci == from_ci and r.to_ci == to_ci
            for r in self.relationships
        ):
            return
        self.relationships.append(
            Relationship(from_ci, to_ci, REL_CONNECTED_TO, SOURCE_ENERGY)
        )

    def _add_derived_battery(
        self, battery_id: str, inverter: ConfigurationItem, facts: BatteryFacts
    ) -> None:
        """A CI for the battery that only its inverter tells about."""
        record = self._records[battery_id]
        dutch = (self.hass.config.language or "en").lower().startswith("nl")
        label = "Thuisbatterij" if dutch else "Home battery"
        values: dict[str, Any] = {
            "name": f"{label} ({inverter.name})",
            "ci_class": CLASS_ENERGY_DEVICE,
            "manufacturer": facts.manufacturer,
            "model": facts.model,
            "serial_number": facts.serial_number,
            "firmware": facts.firmware,
            "area": inverter.area,
        }
        sources = {k: SOURCE_ENERGY for k, v in values.items() if v}
        self._apply_overrides(record, values, sources)
        self.cis[battery_id] = ConfigurationItem(
            ci_id=battery_id,
            first_seen=record["first_seen"],
            floor=inverter.floor,
            present_in_ha=True,
            energy_role=ROLE_BATTERY,
            energy=facts.as_info(),
            derived_from=inverter.ci_id,
            integrations=list(inverter.integrations),
            sources=sources,
            **values,
        )

    @staticmethod
    def _apply_battery_facts(ci: ConfigurationItem, facts: BatteryFacts) -> None:
        """What the battery's entities add to what its device says."""
        for key in ("manufacturer", "model", "serial_number", "firmware"):
            value = getattr(facts, key)
            if value and not getattr(ci, key) and ci.sources.get(key) != SOURCE_MANUAL:
                setattr(ci, key, value)
                ci.sources[key] = SOURCE_ENERGY
        ci.energy.update(facts.as_info())

    @staticmethod
    def _set_energy_role(ci: ConfigurationItem, role: str) -> None:
        ci.energy_role = role
        if ci.sources.get("ci_class") != SOURCE_MANUAL and ci.ci_class in (
            CLASS_HARDWARE,
            CLASS_IOT_DEVICE,
            CLASS_UNKNOWN,
        ):
            ci.ci_class = CLASS_ENERGY_DEVICE
            ci.sources["ci_class"] = SOURCE_ENERGY
            ci.class_reason = None

    @staticmethod
    def _fix_meter_identity(ci: ConfigurationItem, dev_reg: dr.DeviceRegistry) -> None:
        """Meter serials are often hex-encoded ASCII (DSMR equipment id)."""
        if ci.sources.get("serial_number") == SOURCE_MANUAL:
            return
        serial = ci.serial_number
        if not serial:
            for device_id in ci.ha_device_ids:
                device = dev_reg.async_get(device_id)
                serial = next(
                    (
                        ident
                        for domain, ident in (device.identifiers if device else ())
                        if domain in METER_READER_INTEGRATIONS
                    ),
                    None,
                )
                if serial:
                    break
        decoded = decode_equipment_id(serial)
        if decoded and decoded != ci.serial_number:
            ci.serial_number = decoded
            ci.sources["serial_number"] = SOURCE_ENERGY

    def _serial_reader(self, entry_ids: set[str]) -> tuple[str | None, str] | None:
        """Who reads a meter over a P1 cable: (CI id or None, description)."""
        for entry_id in entry_ids:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != "dsmr":
                continue
            port = str(entry.data.get("port") or "")
            host = entry.data.get("host")
            if host:
                ci = next(
                    (
                        c
                        for c in self.cis.values()
                        if host in c.ip_addresses
                        or (c.hostname or "").lower() == str(host).lower()
                    ),
                    None,
                )
                return (ci.ci_id if ci else None), f"network {host}:{port}"
            if port:
                return self._ha_machine, f"USB {port}"
        return None

    def _enrich_meter(
        self, ci: ConfigurationItem, role: str, entry_ids: set[str]
    ) -> None:
        """Make/model from the meter code table, DSMR version from settings."""
        if role == ROLE_ELECTRICITY_METER and (known := lookup_meter(ci.serial_number)):
            brand, model, phases, version = known
            for key, val in (("manufacturer", brand), ("model", model)):
                if (
                    val
                    and not getattr(ci, key)
                    and ci.sources.get(key) != SOURCE_MANUAL
                ):
                    setattr(ci, key, val)
                    ci.sources[key] = SOURCE_ENERGY
            ci.energy.setdefault("meter_code", meter_code(ci.serial_number) or "")
            if phases:
                ci.energy.setdefault("phases", str(phases))
            if version:
                ci.energy.setdefault("protocol", f"DSMR {version}")
        if "protocol" not in ci.energy:
            for entry_id in entry_ids:
                entry = self.hass.config_entries.async_get_entry(entry_id)
                version = entry.data.get("dsmr_version") if entry else None
                if (
                    entry
                    and entry.domain == "dsmr"
                    and (protocol := format_protocol(str(version) if version else None))
                ):
                    ci.energy["protocol"] = protocol
                    break

    @staticmethod
    def _apply_meter_facts(ci: ConfigurationItem, facts: Any) -> None:
        for key, val in (
            ("manufacturer", facts.manufacturer),
            ("model", facts.model),
            ("serial_number", facts.equipment_id),
        ):
            if val and ci.sources.get(key) != SOURCE_MANUAL:
                setattr(ci, key, val)
                ci.sources[key] = SOURCE_ENERGY
        ci.energy.update(facts.as_info())

    def _meter_name(self) -> str:
        language = (self.hass.config.language or "en").lower()
        return "Slimme meter" if language.startswith("nl") else "Smart meter"

    def _ha_ci_for_url(self, url: str | None) -> ConfigurationItem | None:
        """The one present HA CI whose web interface has this URL's host."""
        host = url_host(url)
        if not host:
            return None
        found = [
            ci
            for ci in self.cis.values()
            if ci.present_in_ha
            and ci.ha_device_id
            and url_host(ci.configuration_url) == host
        ]
        return found[0] if len(found) == 1 else None

    def _link_home_assistant(self, dev_reg: dr.DeviceRegistry) -> None:
        """Put what runs on or plugs into the Home Assistant machine under it.

        Supervisor devices: the OS runs on the host, Core, Supervisor and apps
        run on the OS. A radio coordinator (Zigbee, Z-Wave) that HA lists
        without a parent is a stick in the HA machine. The machine on the
        network is the CI with Home Assistant's own IP address.
        """
        has_parent = {r.from_ci for r in self.relationships}
        hassio: dict[str, str] = {}
        apps: list[str] = []
        for ci in self.cis.values():
            if not ci.present_in_ha or "hassio" not in ci.integrations:
                continue
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                device = dev_reg.async_get(device_id or "")
                for domain, ident in device.identifiers if device else ():
                    if domain != "hassio":
                        continue
                    if ident in HASSIO_SPECIAL:
                        hassio.setdefault(ident, ci.ci_id)
                    elif ci.ci_id not in apps:
                        apps.append(ci.ci_id)
        local_ip = getattr(self.hass.config.api, "local_ip", None)
        machine = next(
            (
                ci.ci_id
                for ci in self.cis.values()
                if local_ip and local_ip in ci.ip_addresses
            ),
            None,
        )
        new: list[Relationship] = []

        def link(child: str | None, parent: str | None, rel_type: str) -> None:
            if child and parent and child != parent and child not in has_parent:
                new.append(Relationship(child, parent, rel_type, SOURCE_HA))
                has_parent.add(child)

        host = hassio.get("host") or machine
        self._ha_machine = host
        link(hassio.get("host"), machine, REL_PART_OF)
        os_ci = hassio.get("OS") or host
        link(hassio.get("OS"), host, REL_RUNS_ON)
        for child in (hassio.get("core"), hassio.get("supervisor"), *apps):
            link(child, os_ci, REL_RUNS_ON)

        # USB sticks plug into the machine; the radio network's coordinator
        # (ZHA's top device) is in the stick, or in the machine when there
        # is no single known stick.
        sticks = [
            ci.ci_id
            for ci in self.cis.values()
            if ci.present_in_ha and set(ci.integrations) & USB_STICK_DOMAINS
        ]
        for stick in sticks:
            link(stick, host, REL_CONNECTED_TO)
        has_children = {
            r.to_ci for r in self.relationships if r.type == REL_CONNECTED_TO
        }
        for ci in self.cis.values():
            if ci.ci_id in has_children and (
                set(ci.integrations) & RADIO_COORDINATOR_DOMAINS
                or (ci.manufacturer or "").lower() == "zigbee2mqtt"
            ):
                link(
                    ci.ci_id,
                    sticks[0] if len(sticks) == 1 else host,
                    REL_CONNECTED_TO,
                )
        self.relationships += new

    @callback
    def async_schedule_rebuild(self) -> None:
        """Rebuild soon (debounced), e.g. after a new Zigbee network map."""
        self._debouncer.async_schedule_call()

    def _mesh_entries_available(self) -> bool:
        return bool(self.entry.options.get(CONF_MESH_ENABLED, True)) and any(
            domain in self.hass.config.components
            and domain not in self.excluded_integrations
            for domain in ("zha", "zwave_js")
        )

    def _mesh_entries(self) -> list[NeighborEntry]:
        if not self.entry.options.get(CONF_MESH_ENABLED, True):
            return []
        entries: list[NeighborEntry] = []
        if "zha" not in self.excluded_integrations:
            entries += read_zha(self.hass)
        if self.z2m_mesh is not None and "mqtt" not in self.excluded_integrations:
            entries += self.z2m_mesh.all_entries()
        if "zwave_js" not in self.excluded_integrations:
            entries += read_zwave(self.hass)
        return entries

    def _merge_mesh(self, dev_reg: dr.DeviceRegistry) -> None:
        """Link Zigbee and Z-Wave devices to the node they talk through.

        The mesh knows the real uplink better than HA's via_device (always
        the coordinator or bridge), so its relation replaces that one.
        """
        entries = self._mesh_entries()
        if not entries:
            return
        ci_by_ieee: dict[str, str] = {}
        for ci in self.cis.values():
            for iface in ci.interfaces:
                if iface.kind == "zigbee" and (ieee := normalize_ieee(iface.address)):
                    ci_by_ieee.setdefault(ieee, ci.ci_id)
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                device = dev_reg.async_get(device_id) if device_id else None
                for identifier in device.identifiers if device else ():
                    if ieee := z2m_ieee(identifier) or zwave_key(identifier):
                        ci_by_ieee.setdefault(ieee, ci.ci_id)
        tree = build_tree(entries)
        parent: dict[str, str] = {}
        for ieee, node in tree.items():
            ci_id = ci_by_ieee.get(ieee)
            if ci_id is None:
                continue
            ci = self.cis[ci_id]
            ci.mesh_role = node.device_type
            if ci.transport is None:
                ci.transport = "zwave" if ieee.startswith("zwave:") else "zigbee"
            ci.mesh_neighbors = sorted(
                (
                    {"ci_id": ci_by_ieee[other], "relationship": rel, "lqi": lqi}
                    for other, (rel, lqi) in (node.neighbors or {}).items()
                    if other in ci_by_ieee and ci_by_ieee[other] != ci_id
                ),
                key=lambda n: -(n["lqi"] or 0),
            )
            up = ci_by_ieee.get(node.parent or "")
            if up and up != ci_id:
                ci.mesh_parent, ci.mesh_lqi = up, node.lqi
                parent[ci_id] = up
        if not parent:
            return
        self.relationships = [
            r
            for r in self.relationships
            if not (r.type == REL_CONNECTED_TO and r.from_ci in parent)
        ]
        self.relationships += [
            Relationship(child, up, REL_CONNECTED_TO, SOURCE_MESH)
            for child, up in parent.items()
        ]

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
        for entry_id in device_entry_ids(device):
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
            parents: list[str] = []
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                device = dev_reg.async_get(device_id)
                if device is None or device.via_device_id is None:
                    continue
                parent_ci = ci_by_device.get(device.via_device_id)
                if (
                    parent_ci
                    and parent_ci in self.cis
                    and parent_ci != ci.ci_id
                    and parent_ci not in parents
                ):
                    parents.append(parent_ci)
                    relationships.append(
                        Relationship(ci.ci_id, parent_ci, REL_CONNECTED_TO, SOURCE_HA)
                    )
        return relationships

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "records": self._records,
            "links": sorted(self._links),
            "splits": sorted(self._splits),
            "relations": self._manual_relations,
            "class_icons": self.class_icons,
            "forgotten": self._forgotten,
        }

    def records(self) -> list[dict[str, Any]]:
        """What is kept per item."""
        return list(self._records.values())

    async def async_flush(self) -> None:
        """Write pending changes to disk now."""
        await self._store.async_save(self._data_to_save())
        await self.changes.async_flush()


def _in_use(client: NetworkClient) -> bool:
    """Online, or with a running DHCP lease or a reservation."""
    return client.online or client.static_lease or "dhcp" in client.seen_in


def _near_mac(a: str, b: str) -> bool:
    """Same MAC prefix, last byte at most NEAR_MAC_DISTANCE apart (not equal)."""
    if a[:-3] != b[:-3]:
        return False
    try:
        return 0 < abs(int(a[-2:], 16) - int(b[-2:], 16)) <= NEAR_MAC_DISTANCE
    except ValueError:
        return False


#: Integrations that put the device's protocol version ("3.3") in the
#: software version field. It is not firmware and misled the CVE check.
_PROTOCOL_VERSION_DOMAINS = frozenset({"tuya", "localtuya", "tuya_local"})
_PROTOCOL_VERSION = re.compile(r"^v?\d\.\d$", re.IGNORECASE)


def _firmware(part: _Part) -> str | None:
    """The firmware of a HA device, without protocol versions posing as one."""
    version = part.device.sw_version
    if (
        version
        and _PROTOCOL_VERSION.match(str(version).strip())
        and _PROTOCOL_VERSION_DOMAINS & set(part.domains)
    ):
        return None
    return version


_STRICT_MAC = re.compile(r"^(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", re.IGNORECASE)


def _extra_device_macs(device: dr.DeviceEntry, record: dict[str, Any]) -> list[str]:
    """MACs of a HA device that are not in its connections.

    Some integrations (mesh Wi-Fi among them) identify a device by its MAC
    without listing it as a connection; access point MACs learnt from the
    mesh system are kept in the record. Only values written as a full MAC
    (aa:bb:cc:dd:ee:ff or with dashes) count.
    """
    known = {a.lower() for k, a in device.connections if k == dr.CONNECTION_NETWORK_MAC}
    found: list[str] = []
    for value in [
        *(str(v) for _, v in sorted(device.identifiers)),
        *record.get("learned_macs", []),
    ]:
        if not _STRICT_MAC.match(value.strip()):
            continue
        mac = value.strip().lower().replace("-", ":")
        if mac not in known and mac not in found:
            found.append(mac)
    return found
