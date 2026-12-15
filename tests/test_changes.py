"""Tests for the change history per CI."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.const import DOMAIN

from .test_problems import MAC_A, _esp_device, _snapshot


async def test_change_history(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """Lasting changes are logged once stable; volatile data and gaps are not."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    client = await hass_ws_client(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    freezer.tick(timedelta(minutes=11))
    manager.async_rebuild()
    log = manager.changes
    # Adding the device is logged once it has been there for 10 minutes.
    assert [e["field"] for e in log.as_list(ci.ci_id)] == ["exists"]

    # Offline (no IP, not online) is not a change.
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, [])))
    freezer.tick(timedelta(minutes=11))
    manager.async_rebuild()
    assert len(log.as_list(ci.ci_id)) == 1

    # A short-lived new IP is ignored; a lasting one is logged.
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.9"], online=True))
    )
    freezer.tick(timedelta(minutes=2))
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.3", "fe80::1"], online=True))
    )
    freezer.tick(timedelta(minutes=11))
    manager.async_rebuild()
    changes = log.as_list(ci.ci_id)
    assert len(changes) == 2
    assert changes[0]["field"] == "ip"
    assert changes[0]["old"] == ["192.168.1.2"]
    assert changes[0]["new"] == ["192.168.1.3"]

    # Manual values are logged at once.
    manager.async_set_overrides(ci.ci_id, {"area": "Zolder"})
    latest = log.as_list(ci.ci_id)[0]
    assert latest["field"] == "area" and latest["new"] == "Zolder"
    assert latest["manual"]

    await client.send_json_auto_id({"type": "homecmdb/changes", "ci_id": ci.ci_id})
    msg = await client.receive_json()
    assert msg["success"] and msg["result"]["enabled"]
    assert len(msg["result"]["entries"]) == 3

    # Kept over a restart (baseline too: no new "exists" entry).
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    assert len(manager.changes.as_list(ci.ci_id)) == 3

    # Switched off: nothing kept.
    hass.config_entries.async_update_entry(entry, options={"change_days": 0})
    await hass.async_block_till_done()
    assert not entry.runtime_data.changes.enabled
    assert entry.runtime_data.changes.as_list() == []
