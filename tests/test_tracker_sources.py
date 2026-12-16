"""Tests for router/access point integrations read through their trackers."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import (
    CLASS_NETWORK_DEVICE,
    DOMAIN,
)
from custom_components.homecmdb.wifi import read_wifi

AP_MAC = "f0:9f:c2:00:00:01"
PHONE_MAC = "aa:bb:cc:00:00:01"
PC_MAC = "aa:bb:cc:00:00:02"
REPEATER_MAC = "38:10:d5:00:00:09"
BOX_MAC = "38:10:d5:00:00:01"


def _tracker(
    hass: HomeAssistant,
    domain: str,
    uid: str,
    state: str,
    attrs: dict,
    device_id: str | None = None,
) -> None:
    entry = er.async_get(hass).async_get_or_create(
        "device_tracker", domain, uid, device_id=device_id
    )
    hass.states.async_set(entry.entity_id, state, attrs)


def _setup_unifi(hass: HomeAssistant) -> dict[str, str]:
    dev_reg = dr.async_get(hass)
    unifi = MockConfigEntry(domain="unifi")
    unifi.add_to_hass(hass)
    ap = dev_reg.async_get_or_create(
        config_entry_id=unifi.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, AP_MAC)},
        name="U6 Lite hal",
        manufacturer="Ubiquiti Networks",
        model="U6 Lite",
    )
    # UniFi also creates sensors for its own devices.
    er.async_get(hass).async_get_or_create(
        "sensor", "unifi", "uptime-ap", device_id=ap.id
    )
    # A client device that UniFi only created for its tracker.
    pc = dev_reg.async_get_or_create(
        config_entry_id=unifi.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, PC_MAC)},
        name="desktop",
    )
    _tracker(hass, "unifi", "ap", "home", {"mac": AP_MAC, "ip": "192.168.1.2"}, ap.id)
    _tracker(
        hass,
        "unifi",
        "phone",
        "home",
        {
            "mac": PHONE_MAC,
            "name": "Pixel",
            "ip": "192.168.1.60",
            "ap_mac": AP_MAC,
            "essid": "Thuis-IoT",
            "radio": "na",
            "is_guest": False,
        },
    )
    _tracker(
        hass,
        "unifi",
        "pc",
        "home",
        {"mac": PC_MAC, "ip": "192.168.1.61", "is_guest": False, "vlan": 1},
        pc.id,
    )
    return {"ap": ap.id, "pc": pc.id}


async def test_read_unifi(hass: HomeAssistant) -> None:
    """Access point, band and SSID come from the client trackers."""
    _setup_unifi(hass)
    snap = read_wifi(hass, set())
    assert snap is not None
    assert set(snap.access_points) == {AP_MAC}
    assert snap.access_points[AP_MAC].name == "U6 Lite hal"
    phone = snap.clients[PHONE_MAC]
    assert phone.access_point_mac == AP_MAC
    assert phone.connection_type == "wireless" and phone.band == "5 GHz"
    assert phone.network == "Thuis-IoT" and phone.name == "Pixel"
    assert snap.clients[PC_MAC].connection_type == "wired"
    # The access point's own tracker is no wifi client.
    assert snap.clients[AP_MAC].access_point_mac is None
    assert read_wifi(hass, {"unifi"}) is None


async def test_unifi_merge(hass: HomeAssistant) -> None:
    """Clients link to the UniFi AP; a tracker-only device is no router."""
    ids = _setup_unifi(hass)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    manager = entry.runtime_data
    by_device = {c.ha_device_id: c for c in manager.cis.values() if c.ha_device_id}
    ap = by_device[ids["ap"]]
    pc = by_device[ids["pc"]]
    assert ap.ci_class == CLASS_NETWORK_DEVICE
    assert pc.ci_class != CLASS_NETWORK_DEVICE
    assert "wifi_access_point" in ap.capabilities
    by_mac = {
        i.address: c
        for c in manager.cis.values()
        for i in c.interfaces
        if i.kind == "mac"
    }
    phone = by_mac[PHONE_MAC]
    assert phone.access_point == ap.ci_id and phone.wifi_band == "5 GHz"
    assert phone.ip_addresses == ["192.168.1.60"]
    assert (phone.ci_id, ap.ci_id, "wifi") in {
        (r.from_ci, r.to_ci, r.source) for r in manager.relationships
    }


async def test_read_fritz_by_name(hass: HomeAssistant) -> None:
    """FRITZ!Box names the box or repeater a client is connected to."""
    dev_reg = dr.async_get(hass)
    fritz = MockConfigEntry(domain="fritz")
    fritz.add_to_hass(hass)
    box = dev_reg.async_get_or_create(
        config_entry_id=fritz.entry_id,
        identifiers={("fritz", "box")},
        connections={(dr.CONNECTION_NETWORK_MAC, BOX_MAC)},
        name="FRITZ!Box 7590",
    )
    _tracker(
        hass,
        "fritz",
        "rep",
        "home",
        {"mac": REPEATER_MAC, "ip": "192.168.178.3", "friendly_name": "fritz.repeater"},
    )
    _tracker(
        hass,
        "fritz",
        "phone",
        "home",
        {
            "mac": PHONE_MAC,
            "connected_to": "fritz.repeater",
            "connection_type": "WLAN",
            "ssid": "FRITZ!Box 7590 XY",
        },
    )
    _tracker(
        hass,
        "fritz",
        "pc",
        "not_home",
        {"mac": PC_MAC, "connected_to": "FRITZ!Box 7590", "connection_type": "LAN"},
    )
    snap = read_wifi(hass, set())
    assert snap is not None
    assert snap.clients[PHONE_MAC].access_point_mac == REPEATER_MAC
    assert snap.clients[PHONE_MAC].connection_type == "wireless"
    assert snap.clients[PHONE_MAC].network == "FRITZ!Box 7590 XY"
    pc = snap.clients[PC_MAC]
    assert pc.access_point_mac == BOX_MAC and pc.connection_type == "wired"
    assert not pc.online
    assert snap.access_points[BOX_MAC].ha_device_id == box.id
    assert snap.access_points[REPEATER_MAC].name == "fritz.repeater"


async def test_generic_tracker_and_mikrotik(hass: HomeAssistant) -> None:
    """Integrations without AP data still give MAC, IP and host name."""
    for domain in ("asuswrt", "mikrotik"):
        MockConfigEntry(domain=domain).add_to_hass(hass)
    _tracker(
        hass,
        "asuswrt",
        "pc",
        "home",
        {"mac": PC_MAC, "ip": "192.168.50.10", "host_name": "desktop"},
    )
    _tracker(
        hass,
        "mikrotik",
        "phone",
        "home",
        {"mac": PHONE_MAC, "ip": "192.168.88.20", "ssid": "MikroTik-5G"},
    )
    snap = read_wifi(hass, set())
    assert snap is not None and not snap.access_points
    pc = snap.clients[PC_MAC]
    assert pc.name == "desktop" and pc.ip == "192.168.50.10" and pc.online
    assert pc.connection_type is None
    phone = snap.clients[PHONE_MAC]
    assert phone.connection_type == "wireless" and phone.network == "MikroTik-5G"
