"""Wifi sources: which access point each client is connected to.

A wifi source reads what an existing Home Assistant integration for a mesh
or access-point system already knows (device trackers and their
attributes) and returns it in a vendor-neutral shape. No extra login is
needed: if the integration is set up in HA, HomeCMDB uses it. Supporting
another brand means writing one ``WifiSource`` subclass and registering it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from homeassistant.const import STATE_HOME
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .adapters import normalize_mac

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


WIFI_SOURCES: dict[str, WifiSource] = {
    source.domain: source for source in (TplinkDecoSource(),)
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
