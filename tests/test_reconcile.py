"""Tests for merging devices that reach HA through several integrations."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.reconcile import Fragment, reconcile

UDN = "3a1b2c3d-0000-1111-2222-333344445555"


def _entry(hass: HomeAssistant, domain: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=domain)
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _ci_of(entry: MockConfigEntry, device_id: str):
    return next(
        c for c in entry.runtime_data.cis.values() if device_id in c.ha_device_ids
    )


def test_rules() -> None:
    """Strong identifiers merge, names only suggest, splits block merges."""
    frags = [
        Fragment("a", "Plug", ["shelly"], connections={("mac", "AA-BB-CC-00-11-22")}),
        Fragment("b", "Plug", ["fritz"], identifiers={("fritz", "aabbcc001122")}),
        Fragment("c", "Lamp", ["hue"], serial_number="0000000"),
        Fragment("d", "Lamp", ["zha"], serial_number="0000000"),
        Fragment("e", "Woonkamer TV", ["cast"], manufacturer="Google"),
        Fragment("f", "woonkamer-tv", ["androidtv_remote"]),
    ]
    result = reconcile(frags, set(), set())
    assert ["a", "b"] in result.groups  # MAC as connection and as identifier
    assert ["c"] in result.groups  # junk serial is ignored...
    reasons = {(a, b): r for a, b, r in result.suggestions}
    assert reasons[("c", "d")] == "same_name"  # ...but the name is suggested
    assert reasons[("e", "f")] == "same_name"

    split = reconcile(frags, set(), {("a", "b")})
    assert ["a"] in split.groups and ["b"] in split.groups

    linked = reconcile(frags, {("e", "f")}, set())
    assert ["e", "f"] in linked.groups
    assert linked.reasons["e"] == {"manual"}


def test_name_that_fits_several_devices() -> None:
    """A name matching several unrelated devices is no suggestion."""
    pi = "Raspberry Pi Foundation"
    frags = [
        Fragment("ha", "Raspberry Pi", ["hassio"], manufacturer=pi),
        Fragment("p1", "Raspberry Pi 4", ["glances"], manufacturer=pi),
        Fragment("p2", "Raspberry Pi 4 Kelder", ["systemmonitor"], manufacturer=pi),
        # One TV seen by three integrations: they all match each other.
        Fragment("t1", "Woonkamer TV", ["cast"]),
        Fragment("t2", "Woonkamer TV", ["samsungtv"]),
        Fragment("t3", "Woonkamer TV", ["dlna_dmr"]),
    ]
    found = {(a, b) for a, b, _ in reconcile(frags, set(), set()).suggestions}
    assert not {p for p in found if "ha" in p}
    assert {("t1", "t2"), ("t1", "t3"), ("t2", "t3")} <= found


async def test_auto_merge_and_provenance(hass: HomeAssistant) -> None:
    """Tuya + xtend_tuya and two devices with the same UPnP UDN become one CI."""
    dev_reg = dr.async_get(hass)
    tuya = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "tuya").entry_id,
        identifiers={("tuya", "bf0123456789abcdefgh")},
        name="Stekker bureau",
        manufacturer="Tuya",
    )
    xtend = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "xtend_tuya").entry_id,
        identifiers={("xtend_tuya", "bf0123456789abcdefgh")},
        name="Stekker bureau",
        model="Smart plug",
    )
    av1 = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "dlna_dmr").entry_id,
        connections={(dr.CONNECTION_UPNP, f"uuid:{UDN}")},
        identifiers={("dlna_dmr", "x")},
        name="[AV] Samsung AKG VL3",
        manufacturer="Samsung",
    )
    av2 = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "samsungtv").entry_id,
        connections={(dr.CONNECTION_UPNP, UDN.upper())},
        identifiers={("samsungtv", "y")},
        name="[AV] Samsung AKG VL3",
    )
    entry = await _setup(hass)
    manager = entry.runtime_data

    plug = _ci_of(entry, tuya.id)
    assert plug is _ci_of(entry, xtend.id)
    assert set(plug.integrations) == {"tuya", "xtend_tuya"}
    assert plug.model == "Smart plug"  # filled from the other source
    assert {m.ha_device_id for m in plug.members} == {tuya.id, xtend.id}
    assert all(m.match == ["identifier"] for m in plug.members)

    av = _ci_of(entry, av1.id)
    assert av is _ci_of(entry, av2.id)
    assert len(manager.cis) == 2
    assert manager.suggestions == []


async def test_manual_merge_split_and_dismiss(
    hass: HomeAssistant, hass_ws_client, hass_storage
) -> None:
    """Weak matches are suggested; merge, split and dismiss work and persist."""
    dev_reg = dr.async_get(hass)
    cast = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "cast").entry_id,
        identifiers={("cast", "c1")},
        name="DIW7022-9431B9",
    )
    remote = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "androidtv_remote").entry_id,
        identifiers={("androidtv_remote", "r1")},
        name="DIW7022-9431B9",
    )
    entry = await _setup(hass)
    manager = entry.runtime_data
    ci_cast, ci_remote = _ci_of(entry, cast.id).ci_id, _ci_of(entry, remote.id).ci_id

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/inventory"})
    result = (await client.receive_json())["result"]
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["reason"] == "same_name"

    await client.send_json_auto_id(
        {"type": "homecmdb/merge", "ci_ids": [ci_cast, ci_remote]}
    )
    msg = await client.receive_json()
    assert msg["success"]
    merged = msg["result"]["ci_id"]
    assert set(manager.cis[merged].ha_device_ids) == {cast.id, remote.id}
    assert manager.suggestions == []

    # Survives a reload with the same CI id.
    await manager.async_flush()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    assert set(manager.cis[merged].ha_device_ids) == {cast.id, remote.id}

    # Undo: split one source off again; no new suggestion for that pair.
    other = ci_remote if merged == ci_cast else ci_cast
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "homecmdb/split", "ci_id": merged, "record_id": other}
    )
    assert (await client.receive_json())["success"]
    assert merged in manager.cis and other in manager.cis
    assert manager.suggestions == []

    # Merge again (overrides the split), then dismissing works on new pairs.
    assert manager.async_merge([merged, other]) == merged
    assert len(manager.cis) == 1
    manager.async_split(merged, other)
    manager.async_dismiss(merged, other)
    assert manager.suggestions == []


async def test_merge_network_only_device(hass: HomeAssistant) -> None:
    """A device only the router knows can be merged into a HA device by hand."""
    from custom_components.homecmdb.adapters import (
        NetworkClient,
        NetworkSnapshot,
        RouterInfo,
    )

    dev_reg = dr.async_get(hass)
    cast = dev_reg.async_get_or_create(
        config_entry_id=_entry(hass, "cast").entry_id,
        identifiers={("cast", "c1")},
        name="Keuken speaker",
    )
    entry = await _setup(hass)
    manager = entry.runtime_data
    mac = "aa:aa:aa:00:00:09"
    manager.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="fw"),
            clients={
                mac: NetworkClient(
                    mac=mac,
                    ips=["192.168.1.50"],
                    hostname="keuken-speaker",
                    online=True,
                )
            },
        )
    )
    net_ci = next(c for c in manager.cis.values() if c.hostname == "keuken-speaker")
    cast_ci = _ci_of(entry, cast.id)
    merged = manager.async_merge([cast_ci.ci_id, net_ci.ci_id])
    assert merged == cast_ci.ci_id
    ci = manager.cis[merged]
    assert ci.ip_addresses == ["192.168.1.50"]
    assert ci.online is True
    assert net_ci.ci_id not in manager.cis


def test_near_mac_is_only_a_suggestion() -> None:
    """MACs one apart: suggested, never merged; two network-only: nothing."""
    from custom_components.homecmdb.reconcile import Fragment, reconcile

    ha = Fragment(
        "a", "Plug", domains=["shelly"], connections={("mac", "02:00:00:00:00:10")}
    )
    net = Fragment(
        "b", "", connections={("mac", "02:00:00:00:00:12")}, network_only=True
    )
    far = Fragment(
        "c", "", connections={("mac", "02:00:00:00:00:20")}, network_only=True
    )
    net2 = Fragment(
        "d", "", connections={("mac", "02:00:00:00:00:13")}, network_only=True
    )
    result = reconcile([ha, net, far, net2], set(), set())
    assert all(len(g) == 1 for g in result.groups)
    reasons = {(a, b): r for a, b, r in result.suggestions}
    assert reasons.get(("a", "b")) == "near_mac"
    assert ("b", "d") not in reasons and ("a", "c") not in reasons
