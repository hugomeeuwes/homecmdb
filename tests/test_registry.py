"""Tests for the registry helpers."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.registry import all_devices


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
