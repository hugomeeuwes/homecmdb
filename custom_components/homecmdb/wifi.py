"""Wifi sources: which access point each client is connected to.

A wifi source reads what an existing Home Assistant integration for a mesh
or access-point system already knows (device trackers and their
attributes) and returns it in a vendor-neutral shape. No extra login is
needed: if the integration is set up in HA, HomeCMDB uses it. Integrations
with router trackers are found by what those trackers say, not by brand; only
a brand that tells more in its own way needs a ``WifiSource`` subclass.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from homeassistant.components.device_tracker import ATTR_SOURCE_TYPE, SourceType
from homeassistant.config_entries import ConfigEntryState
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
    the client on the network map, also without a router adapter. Band,
    SSID and wired or wireless are read when the attributes say so in plain
    words. Brands that tell it in their own way, or that name the access
    point, override ``details`` or ``tracker_ap``.
    """

    def __init__(self, domain: str) -> None:
        """Read trackers of integration ``domain``."""
        self.domain = domain

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        """Access point (``ap_mac`` or ``ap_name``), connection, band, network."""
        raw = str(attrs.get("connection_type") or "").strip().lower()
        band = _plain_band(attrs.get("band")) or _plain_band(raw)
        network = attrs.get("ssid") or None
        if band or network:
            connection = CONNECTION_WIRELESS
        else:
            connection = _CONNECTIONS.get(raw)
        return {"connection": connection, "band": band, "network": network}

    def tracker_ap(
        self, dev_reg: dr.DeviceRegistry, entry: er.RegistryEntry
    ) -> str | None:
        """MAC of the access point this tracker itself belongs to, if any."""
        return None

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
            # One tracker per access point: the one that sees the client wins.
            if not online and (seen := clients.get(mac)) and seen.online:
                continue
            info = self.details(attrs, online)
            name = (
                attrs.get("host_name")
                or attrs.get("hostname")
                or attrs.get("name")
                or _name(state)
            )
            ap_mac = normalize_mac(info.get("ap_mac"))
            if ap_mac is None and online:
                ap_mac = self.tracker_ap(dev_reg, entry)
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


_CONNECTIONS = {
    "wired": CONNECTION_WIRED,
    "ethernet": CONNECTION_WIRED,
    "lan": CONNECTION_WIRED,
    "wireless": CONNECTION_WIRELESS,
    "wifi": CONNECTION_WIRELESS,
    "wi-fi": CONNECTION_WIRELESS,
    "wlan": CONNECTION_WIRELESS,
}
_PLAIN_BAND = re.compile(r"(2\.4|5|6)\s*g(?:hz)?\b", re.IGNORECASE)


def _plain_band(value: Any) -> str | None:
    """Normalise a band written out ("5 GHz", "2.4G"); None for anything else."""
    match = _PLAIN_BAND.match(str(value or "").strip())
    return f"{match[1]} GHz" if match else None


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


class DevoloSource(TrackerSource):
    """devolo Home Network: every adapter with wifi has its own config entry
    and its own trackers, so the entry tells the access point; ``wifi`` is
    Main or Guest."""

    def __init__(self) -> None:
        """Read the ``devolo_home_network`` integration."""
        super().__init__("devolo_home_network")

    def details(self, attrs: Mapping[str, Any], online: bool) -> dict[str, Any]:
        info = super().details(attrs, online)
        network = str(attrs.get("wifi") or "").lower()
        if network in ("main", "guest"):
            info["network"] = network
            info["connection"] = CONNECTION_WIRELESS
        return info

    def tracker_ap(
        self, dev_reg: dr.DeviceRegistry, entry: er.RegistryEntry
    ) -> str | None:
        if entry.config_entry_id is None:
            return None
        for device in dr.async_entries_for_config_entry(dev_reg, entry.config_entry_id):
            if any(identifier[0] == self.domain for identifier in device.identifiers):
                return _device_mac(dev_reg, device.id)
        return None


_OMADA_RADIOS = {0: "2.4 GHz", 1: "5 GHz", 2: "5 GHz", 3: "6 GHz"}


class OmadaSource(TrackerSource):
    """TP-Link Omada: the integration's own client and device lists.

    Its trackers only carry MAC, IP and host name and start switched off, but
    the lists it already keeps in memory name the access point, SSID and
    radio of every wifi client. Nothing extra is asked of the controller.
    Wired clients are not in there; SNMP on the switch tells their port.
    """

    def __init__(self) -> None:
        """Read the ``tplink_omada`` integration."""
        super().__init__("tplink_omada")

    def read(self, hass: HomeAssistant) -> WifiSnapshot | None:
        dev_reg = dr.async_get(hass)
        aps: dict[str, AccessPoint] = {}
        clients: dict[str, WifiClient] = {}
        for entry in hass.config_entries.async_entries(self.domain):
            if entry.state is not ConfigEntryState.LOADED:
                continue
            for raw in _omada_list(entry.runtime_data, "devices_coordinator"):
                mac = normalize_mac(raw.get("mac"))
                if mac is None or raw.get("type") != "ap":
                    continue
                device = dev_reg.async_get_device(
                    connections={(dr.CONNECTION_NETWORK_MAC, mac)}
                )
                aps[mac] = AccessPoint(
                    mac=mac,
                    name=raw.get("name") or mac,
                    ha_device_id=device.id if device else None,
                    main=True,
                    online=raw.get("statusCategory") == 1,
                )
            for raw in _omada_list(entry.runtime_data, "clients_coordinator"):
                if (mac := normalize_mac(raw.get("mac"))) is None:
                    continue
                clients[mac] = WifiClient(
                    mac=mac,
                    access_point_mac=normalize_mac(raw.get("apMac")),
                    connection_type=CONNECTION_WIRELESS,
                    band=_OMADA_RADIOS.get(raw.get("radioId")),
                    network=raw.get("ssid") or ("guest" if raw.get("guest") else None),
                    # The controller fills in the MAC when there is no name.
                    name=next(
                        (
                            name
                            for key in ("hostName", "name")
                            if (name := raw.get(key))
                            and name != "--"
                            and normalize_mac(name) != mac
                        ),
                        None,
                    ),
                    ip=raw.get("ip") or None,
                    online=raw.get("active", True),
                )
        # Trackers add the devices that are not connected now.
        trackers = super().read(hass)
        if not aps and not clients:
            return trackers
        snapshot = WifiSnapshot(aps, clients, self.domain)
        if trackers is not None:
            snapshot.merge(trackers)
            for mac, client in clients.items():
                if (tracked := trackers.clients.get(mac)) is not None:
                    client.ha_device_id = tracked.ha_device_id
        for mac in aps:
            snapshot.clients.pop(mac, None)
        return snapshot


def _omada_list(controller: Any, name: str) -> list[dict[str, Any]]:
    """Raw items of one of the integration's lists; [] when it changed shape."""
    data = getattr(getattr(controller, name, None), "data", None)
    if not isinstance(data, Mapping):
        return []
    return [
        raw
        for item in data.values()
        if isinstance(raw := getattr(item, "raw_data", None), dict)
    ]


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


#: Brands that tell more than the generic trackers do. They win per client.
WIFI_SOURCES: dict[str, WifiSource] = {
    source.domain: source
    for source in (
        TplinkDecoSource(),
        UnifiSource(),
        FritzSource(),
        DevoloSource(),
        OmadaSource(),
    )
}


def wifi_sources(hass: HomeAssistant, excluded: set[str]) -> list[WifiSource]:
    """Return the sources in use: known brands first, then every other
    integration, core or custom, whose router trackers carry a MAC address."""
    ent_reg = er.async_get(hass)
    generic: set[str] = set()
    for state in hass.states.async_all("device_tracker"):
        if (
            state.attributes.get(ATTR_SOURCE_TYPE) == SourceType.ROUTER
            and normalize_mac(state.attributes.get("mac"))
            and (entry := ent_reg.async_get(state.entity_id)) is not None
        ):
            generic.add(entry.platform)
    return [
        source
        for domain, source in WIFI_SOURCES.items()
        if domain not in excluded and hass.config_entries.async_entries(domain)
    ] + [
        TrackerSource(domain)
        for domain in sorted(generic - excluded - set(WIFI_SOURCES))
    ]


def read_wifi(hass: HomeAssistant, excluded: set[str]) -> WifiSnapshot | None:
    """Combine all wifi sources whose integration is set up and not excluded."""
    snapshot: WifiSnapshot | None = None
    for source in wifi_sources(hass, excluded):
        data = source.read(hass)
        if data is None:
            continue
        if snapshot is None:
            snapshot = data
        else:
            snapshot.merge(data)
    return snapshot
