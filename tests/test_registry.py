"""Tests for the registry helpers."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.registry import all_devices, device_by_mac


async def test_all_devices_gives_entries(hass: HomeAssistant) -> None:
    """Every device entry comes back, whatever iterating the registry yields."""
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    reg = dr.async_get(hass)
    one = reg.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("t", "1")}
    )
    two = reg.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("t", "2")}
    )
    devices = all_devices(reg)
    assert all(isinstance(d, dr.DeviceEntry) for d in devices)
    assert {d.id for d in devices} == {one.id, two.id}


async def test_device_by_mac_prefers_the_integration(
    hass: HomeAssistant, caplog
) -> None:
    """Of several entries with one address, the asked integration's wins."""
    mac = "02:00:00:00:00:01"
    made = {}
    for domain in ("router", "wifi"):
        entry = MockConfigEntry(domain=domain)
        entry.add_to_hass(hass)
        made[domain] = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        )
    assert device_by_mac(hass, mac, "wifi").id == made["wifi"].id
    assert device_by_mac(hass, mac, "other") is not None
    assert device_by_mac(hass, "02:00:00:00:00:02", "wifi") is None
    assert "deprecated" not in caplog.text
