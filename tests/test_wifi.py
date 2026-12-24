"""Tests for wifi sources (TP-Link Deco) and merging them into the inventory."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.wifi import read_wifi

MAIN_MAC = "50:91:e3:00:00:01"
SAT_MAC = "50:91:e3:00:00:02"
PHONE_MAC = "aa:aa:aa:00:00:10"
GUEST_MAC = "aa:aa:aa:00:00:11"
TV_MAC = "aa:aa:aa:00:00:12"


def _setup_deco(hass: HomeAssistant) -> dict[str, str]:
    """Register what ha-tplink-deco creates: Deco devices and trackers."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    deco = MockConfigEntry(domain="tplink_deco")
    deco.add_to_hass(hass)
    mobile = MockConfigEntry(domain="mobile_app")
    mobile.add_to_hass(hass)

    main = dev_reg.async_get_or_create(
        config_entry_id=deco.entry_id,
        identifiers={("tplink_deco", MAIN_MAC)},
        name="Deco woonkamer",
        model="X50",
    )
    sat = dev_reg.async_get_or_create(
        config_entry_id=deco.entry_id,
        identifiers={("tplink_deco", SAT_MAC)},
        name="Deco zolder",
        model="X50",
        via_device_id=main.id,
    )
    phone = dev_reg.async_get_or_create(
        config_entry_id=mobile.entry_id,
        identifiers={("mobile_app", "phone")},
        connections={(dr.CONNECTION_NETWORK_MAC, PHONE_MAC)},
        name="Telefoon Kim",
    )

    def tracker(uid: str, device_id: str, state: str, attrs: dict) -> None:
        entry = ent_reg.async_get_or_create(
            "device_tracker", "tplink_deco", uid, device_id=device_id
        )
        hass.states.async_set(entry.entity_id, state, attrs)

    tracker(
        "deco_main",
        main.id,
        "home",
        {
            "mac": MAIN_MAC.upper().replace(":", "-"),
            "master": True,
            "bssid_band5": "x",
            "connection_type": ["wired"],
        },
    )
    tracker(
        "deco_sat",
        sat.id,
        "home",
        {"mac": SAT_MAC, "master": False, "bssid_band5": "y", "deco_mac": MAIN_MAC},
    )
    # Client trackers sit on the Deco's device ("link client devices" off).
    tracker(
        "client_phone",
        sat.id,
        "home",
        {
            "mac": PHONE_MAC,
            "deco_mac": SAT_MAC,
            "connection_type": "band5",
            "interface": "main",
            "ip_address": "192.168.1.50",
        },
    )
    tracker(
        "client_guest",
        main.id,
        "home",
        {
            "mac": GUEST_MAC,
            "deco_mac": MAIN_MAC,
            "connection_type": "band2_4",
            "interface": "guest",
            "friendly_name": "Laptop bezoek",
            "ip_address": "192.168.1.60",
        },
    )
    tracker(
        "client_tv",
        main.id,
        "not_home",
        {"mac": TV_MAC, "deco_mac": MAIN_MAC, "connection_type": "wired"},
    )
    return {"main": main.id, "sat": sat.id, "phone": phone.id}


async def test_read_tplink_deco(hass: HomeAssistant) -> None:
    """Deco and client trackers become access points and clients."""
    ids = _setup_deco(hass)
    snapshot = read_wifi(hass, set())
    assert snapshot is not None
    assert set(snapshot.access_points) == {MAIN_MAC, SAT_MAC}
    assert snapshot.access_points[MAIN_MAC].main
    sat = snapshot.access_points[SAT_MAC]
    assert not sat.main and sat.uplink_mac == MAIN_MAC
    assert sat.ha_device_id == ids["sat"]

    phone = snapshot.clients[PHONE_MAC]
    assert phone.access_point_mac == SAT_MAC
    assert (phone.connection_type, phone.band, phone.network) == (
        "wireless",
        "5 GHz",
        "main",
    )
    assert phone.ha_device_id is None  # tracker is on the Deco's device
    tv = snapshot.clients[TV_MAC]
    assert tv.connection_type == "wired" and tv.band is None and not tv.online

    assert read_wifi(hass, {"tplink_deco"}) is None


async def test_wifi_merge(hass: HomeAssistant) -> None:
    """Clients link to their Deco; satellites to the main Deco; no router."""
    ids = _setup_deco(hass)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    manager = entry.runtime_data
    by_device = {c.ha_device_id: c for c in manager.cis.values() if c.ha_device_id}
    main, sat, phone = (
        by_device[ids["main"]],
        by_device[ids["sat"]],
        by_device[ids["phone"]],
    )
    by_mac = {
        i.address: c
        for c in manager.cis.values()
        for i in c.interfaces
        if i.kind == "mac"
    }

    # The Deco CIs got their MAC, so no separate network-only CI appears.
    assert by_mac[MAIN_MAC] is main and by_mac[SAT_MAC] is sat
    assert "wifi_access_point" in main.capabilities

    assert phone.access_point == sat.ci_id
    assert phone.wifi_band == "5 GHz" and phone.wifi_network == "main"
    assert phone.online is True and phone.ip_addresses == ["192.168.1.50"]

    guest = by_mac[GUEST_MAC]
    assert guest.ha_device_id is None and guest.name == "Laptop bezoek"
    assert guest.wifi_network == "guest" and guest.access_point == main.ci_id
    tv = by_mac[TV_MAC]
    assert tv.connection_type == "wired" and tv.online is False

    rels = {(r.from_ci, r.to_ci, r.source) for r in manager.relationships}
    assert (phone.ci_id, sat.ci_id, "wifi") in rels
    assert (guest.ci_id, main.ci_id, "wifi") in rels
    assert (sat.ci_id, main.ci_id, "wifi") in rels
    # The HA via_device relation of the satellite was replaced, not doubled.
    assert sum(1 for r in manager.relationships if r.from_ci == sat.ci_id) == 1

    # Roaming: the phone moves to the main Deco.
    state = hass.states.get(
        er.async_get(hass).async_get_entity_id(
            "device_tracker", "tplink_deco", "client_phone"
        )
    )
    hass.states.async_set(
        state.entity_id, "home", {**state.attributes, "deco_mac": MAIN_MAC}
    )
    manager.async_rebuild()
    phone = manager.cis[phone.ci_id]
    assert phone.access_point == main.ci_id
    assert [r.to_ci for r in manager.relationships if r.from_ci == phone.ci_id] == [
        main.ci_id
    ]


async def test_router_item_of_access_point_is_folded_in(
    hass: HomeAssistant, hass_storage
) -> None:
    """A network-only item the router made for a Deco's MAC joins that Deco."""
    from custom_components.homecmdb.const import STORAGE_KEY, STORAGE_VERSION

    hass_storage[STORAGE_KEY] = {
        "version": STORAGE_VERSION,
        "key": STORAGE_KEY,
        "data": {
            "records": {
                "ci_oldrouter1": {
                    "mac": MAIN_MAC,
                    "first_seen": "2026-01-01T00:00:00+00:00",
                    "hostname": "deco-x50",
                }
            }
        },
    }
    ids = _setup_deco(hass)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    manager = entry.runtime_data
    assert "ci_oldrouter1" not in manager.cis
    manager.async_rebuild()  # the next rebuild carries the history over
    main = next(c for c in manager.cis.values() if c.ha_device_id == ids["main"])
    assert main.first_seen == "2026-01-01T00:00:00+00:00"
    # Only exact MACs: the satellite (same model) stays its own item.
    sat = next(c for c in manager.cis.values() if c.ha_device_id == ids["sat"])
    assert sat.ci_id != main.ci_id
