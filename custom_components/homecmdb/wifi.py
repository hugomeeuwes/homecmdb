"""Wifi sources: which access point each client is connected to.

A wifi source reads what an existing Home Assistant integration for a mesh
or access-point system already knows (device trackers and their
attributes) and returns it in a vendor-neutral shape. No extra login is
needed: if the integration is set up in HA, HomeCMDB uses it. Supporting
another brand means writing one ``WifiSource`` subclass and registering it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from homeassistant.const import STATE_HOME
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .adapters import normalize_mac
from .registry import all_devices

CONNECTION_WIRED = "wired"
CONNECTION_WIRELESS = "wireless"


@dataclass(slots=True)
class AccessPoint:
    """One access point / mesh node."""

    mac: str
    name: str
    ha_device_id: str | None = None
    #: MAC of the node this one gets its backhaul from (mesh satellites).
    uplink_mac: str | None = None
    main: bool = False
    online: bool = True


@dataclass(slots=True)
class WifiClient:
    """One client as an access point system sees it."""

    mac: str
    access_point_mac: str | None
    connection_type: str | None = None  # wired / wireless
    band: str | None = None  # "2.4 GHz", "5 GHz", "6 GHz"
    network: str | None = None  # main / guest / iot / ...
    name: str | None = None
    ip: str | None = None
    online: bool = False
    ha_device_id: str | None = None  # device that owns the tracker, if its own


@dataclass(slots=True)
class WifiSnapshot:
    """Everything the wifi sources know right now."""

    access_points: dict[str, AccessPoint]
    clients: dict[str, WifiClient]
    source: str

    def merge(self, other: WifiSnapshot) -> None:
        """Add another source's data; the first source wins on conflicts."""
        for mac, ap in other.access_points.items():
            self.access_points.setdefault(mac, ap)
        for mac, client in other.clients.items():
            self.clients.setdefault(mac, client)


class WifiSource(ABC):
    """Reads access point data from an HA integration's entities."""

    #: Integration domain this source reads (also its key).
    domain: ClassVar[str]

    @abstractmethod
    def read(self, hass: HomeAssistant) -> WifiSnapshot | None:
        """Return a snapshot, or None when the integration has no data."""


_BANDS = {
    "band2_4": "2.4 GHz",
    "band5": "5 GHz",
    "band5_1": "5 GHz",
    "band5_2": "5 GHz",
    "band6": "6 GHz",
}


class TplinkDecoSource(WifiSource):
    """TP-Link Deco via the custom integration ``tplink_deco``.

    That integration (github.com/amosyuen/ha-tplink-deco) creates a
    device_tracker per Deco and per client. Deco trackers carry the BSSIDs
    and, for satellites, the main Deco in ``deco_mac``; client trackers carry
    ``deco_mac`` (the Deco they are on), ``connection_type`` (band2_4, band5,
    wired, ...) and ``interface`` (main, guest, ...).
    """

    domain = "tplink_deco"

    def read(self, hass: HomeAssistant) -> WifiSnapshot | None:
        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)
        aps: dict[str, AccessPoint] = {}
        clients: dict[str, WifiClient] = {}
        for entry in list(ent_reg.entities.values()):
            if entry.platform != self.domain or entry.domain != "device_tracker":
                continue
            state = hass.states.get(entry.entity_id)
            if state is None:
                continue
            attrs = state.attributes
            mac = normalize_mac(attrs.get("mac")) or _device_mac(
                dev_reg, entry.device_id
            )
            if mac is None:
                continue
            if _is_deco(attrs):
                aps[mac] = AccessPoint(
                    mac=mac,
                    name=_name(state),
                    ha_device_id=entry.device_id,
                    uplink_mac=normalize_mac(attrs.get("deco_mac")),
                    main=bool(attrs.get("master")) or not attrs.get("deco_mac"),
                    online=state.state == STATE_HOME,
                )
                continue
            raw_type = str(attrs.get("connection_type") or "").lower()
            if raw_type == "wired":
                connection, band = CONNECTION_WIRED, None
            elif raw_type:
                connection, band = CONNECTION_WIRELESS, _BANDS.get(raw_type, raw_type)
            else:
                connection = band = None
            # Without "link client devices" the tracker sits on the Deco's
            # device; only a device with the client's own MAC is the client.
            own_device = (
                entry.device_id
                if _device_mac(dev_reg, entry.device_id) == mac
                else None
            )
            clients[mac] = WifiClient(
                mac=mac,
                access_point_mac=normalize_mac(attrs.get("deco_mac")),
                connection_type=connection,
                band=band,
                network=str(attrs["interface"]).lower()
                if attrs.get("interface")
                else None,
                name=attrs.get("ui_device_name") or _name(state),
                ip=attrs.get("ip_address") or attrs.get("ip") or None,
                online=state.state == STATE_HOME,
                ha_device_id=own_device,
            )
        if not aps and not clients:
            return None
        # A client tracker can also exist for a Deco; the Deco wins.
        for mac in aps:
            clients.pop(mac, None)
        return WifiSnapshot(aps, clients, self.domain)


def _is_deco(attrs: Any) -> bool:
    return any(
        key in attrs
        for key in ("bssid_band2_4", "bssid_band5", "master", "internet_online")
    )


def _name(state: State) -> str:
    return state.attributes.get("friendly_name") or state.entity_id


def _device_mac(dev_reg: dr.DeviceRegistry, device_id: str | None) -> str | None:
    if device_id is None or (device := dev_reg.async_get(device_id)) is None:
        return None
    for kind, address in device.connections:
        if kind == dr.CONNECTION_NETWORK_MAC:
            return normalize_mac(address)
    return None


class TrackerSource(WifiSource):
    """Any router or access point integration that creates device trackers.

    Most router integrations in Home Assistant (UniFi, FRITZ!Box, Omada,
    MikroTik, ASUSWRT, Netgear, ...) create a ``device_tracker`` per client
    with at least its MAC and often its IP and host name. That alone puts
    the client on the network map, also without a router adapter. Brands
    whose trackers also tell the access point, band or SSID override
    ``details``.
    """

    def __init__(self, domain: str) -> None:
        """Read trackers of integration ``domain``."""
        self.domain = domain

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        """Access point (``ap_mac`` or ``ap_name``), connection, band, network."""
        return {}

    def read(self, hass: HomeAssistant) -> WifiSnapshot | None:
        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)
        clients: dict[str, WifiClient] = {}
        ap_refs: dict[str, str | None] = {}  # AP mac -> name, if known
        ap_names: dict[str, str] = {}  # client index by lower-case name
        wanted_names: set[str] = set()
        named_clients: list[tuple[str, str]] = []  # (client mac, AP name)
        for entry in list(ent_reg.entities.values()):
            if entry.platform != self.domain or entry.domain != "device_tracker":
                continue
            state = hass.states.get(entry.entity_id)
            if state is None:
                continue
            attrs = state.attributes
            mac = normalize_mac(attrs.get("mac")) or _device_mac(
                dev_reg, entry.device_id
            )
            if mac is None:
                continue
            online = state.state == STATE_HOME
            info = self.details(attrs, online)
            name = (
                attrs.get("host_name")
                or attrs.get("hostname")
                or attrs.get("name")
                or _name(state)
            )
            ap_mac = normalize_mac(info.get("ap_mac"))
            if ap_mac == mac:
                ap_mac = None
            clients[mac] = WifiClient(
                mac=mac,
                access_point_mac=ap_mac,
                connection_type=info.get("connection"),
                band=info.get("band"),
                network=info.get("network"),
                name=name,
                ip=attrs.get("ip") or attrs.get("ip_address") or None,
                online=online,
                ha_device_id=entry.device_id
                if _device_mac(dev_reg, entry.device_id) == mac
                else None,
            )
            for key in (name, _name(state)):
                if key:
                    ap_names.setdefault(str(key).strip().lower(), mac)
            if ap_mac:
                ap_refs.setdefault(ap_mac, None)
            elif ap_name := info.get("ap_name"):
                wanted_names.add(str(ap_name).strip().lower())
                named_clients.append((mac, str(ap_name)))
        # Access points known only by name (FRITZ!Box mesh): look them up
        # among this integration's trackers and devices.
        if wanted_names:
            for device in all_devices(dev_reg):
                if self.domain not in _device_domains(hass, device):
                    continue
                dev_mac = _device_mac(dev_reg, device.id)
                for key in (device.name_by_user, device.name):
                    if dev_mac and key:
                        ap_names.setdefault(key.strip().lower(), dev_mac)
            for client_mac, ap_name in named_clients:
                ap_mac = ap_names.get(ap_name.strip().lower())
                if ap_mac and ap_mac != client_mac:
                    clients[client_mac].access_point_mac = ap_mac
                    ap_refs.setdefault(ap_mac, ap_name)
        if not clients:
            return None
        aps: dict[str, AccessPoint] = {}
        for ap_mac, ap_name in ap_refs.items():
            own = clients.get(ap_mac)
            device = dev_reg.async_get_device(
                connections={(dr.CONNECTION_NETWORK_MAC, ap_mac)}
            )
            aps[ap_mac] = AccessPoint(
                mac=ap_mac,
                name=(device and (device.name_by_user or device.name))
                or ap_name
                or (own.name if own else None)
                or ap_mac,
                ha_device_id=device.id if device else None,
                # No mesh hierarchy known: every access point stands alone.
                main=True,
                online=own.online if own else True,
            )
        # An access point is not a wifi client of itself or another AP.
        for ap_mac in aps:
            if (own := clients.get(ap_mac)) is not None:
                own.access_point_mac = None
                own.connection_type = own.band = own.network = None
        return WifiSnapshot(aps, clients, self.domain)


_UNIFI_RADIOS = {"ng": "2.4 GHz", "na": "5 GHz", "6e": "6 GHz"}


class UnifiSource(TrackerSource):
    """UniFi Network: client trackers carry ``ap_mac``, ``essid``, ``radio``."""

    def __init__(self) -> None:
        """Read the ``unifi`` integration."""
        super().__init__("unifi")

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        wireless = any(attrs.get(k) for k in ("ap_mac", "essid", "radio"))
        if wireless:
            connection = CONNECTION_WIRELESS
        elif online and "is_guest" in attrs:
            # Connected-only attributes are there, but no radio: a cable.
            connection = CONNECTION_WIRED
        else:
            connection = None
        radio = str(attrs.get("radio") or "").lower()
        network = attrs.get("essid") or None
        if attrs.get("is_guest") and not network:
            network = "guest"
        return {
            "ap_mac": attrs.get("ap_mac"),
            "connection": connection,
            "band": _UNIFI_RADIOS.get(radio, radio or None) if wireless else None,
            "network": network,
        }


class FritzSource(TrackerSource):
    """FRITZ!Box: ``connected_to`` names the box or repeater, ``connection_type``
    is LAN or WLAN, plus the ``ssid``."""

    def __init__(self) -> None:
        """Read the ``fritz`` integration."""
        super().__init__("fritz")

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        raw = str(attrs.get("connection_type") or "").lower()
        connection = {"lan": CONNECTION_WIRED, "wlan": CONNECTION_WIRELESS}.get(raw)
        return {
            "ap_name": attrs.get("connected_to") or None,
            "connection": connection,
            "network": attrs.get("ssid") or None,
        }


class MikrotikSource(TrackerSource):
    """MikroTik: wireless clients carry ``ssid`` (and ``interface``)."""

    def __init__(self) -> None:
        """Read the ``mikrotik`` integration."""
        super().__init__("mikrotik")

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        if not attrs.get("ssid"):
            return {}
        return {"connection": CONNECTION_WIRELESS, "network": attrs["ssid"]}


def _device_domains(hass: HomeAssistant, device: dr.DeviceEntry) -> set[str]:
    domains = {d for d, _ in device.identifiers}
    if hasattr(type(device), "config_entry_id"):  # newer HA: one entry
        entry_ids = [device.config_entry_id] if device.config_entry_id else []
    else:
        entry_ids = list(device.config_entries)
    for entry_id in entry_ids:
        if (entry := hass.config_entries.async_get_entry(entry_id)) is not None:
            domains.add(entry.domain)
    return domains


WIFI_SOURCES: dict[str, WifiSource] = {
    source.domain: source
    for source in (
        # Sources that know the access point come first: they win per client.
        TplinkDecoSource(),
        UnifiSource(),
        FritzSource(),
        MikrotikSource(),
        TrackerSource("tplink_omada"),
        TrackerSource("asuswrt"),
        TrackerSource("netgear"),
        TrackerSource("keenetic_ndms2"),
        TrackerSource("huawei_lte"),
        TrackerSource("ruckus_unleashed"),
        TrackerSource("vodafone_station"),
        TrackerSource("nmap_tracker"),
    )
}


def read_wifi(hass: HomeAssistant, excluded: set[str]) -> WifiSnapshot | None:
    """Combine all wifi sources whose integration is set up and not excluded."""
    snapshot: WifiSnapshot | None = None
    for domain, source in WIFI_SOURCES.items():
        if domain in excluded or not hass.config_entries.async_entries(domain):
            continue
        data = source.read(hass)
        if data is None:
            continue
        if snapshot is None:
            snapshot = data
        else:
            snapshot.merge(data)
    return snapshot
