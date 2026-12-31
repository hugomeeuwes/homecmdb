"""Helpers for Home Assistant's registries that work across HA versions."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr


def all_devices(dev_reg: dr.DeviceRegistry) -> list[dr.DeviceEntry]:
    """Every device entry, without using ``devices`` as a mapping.

    Newer Home Assistant yields entries when iterating ``devices`` and warns
    about ``.values()``; older versions yield device ids, which are looked up.
    """
    devices: list[dr.DeviceEntry] = []
    for item in dev_reg.devices:
        if isinstance(item, str):
            item = dev_reg.async_get(item)
        if item is not None:
            devices.append(item)
    return devices


def device_by_mac(
    hass: HomeAssistant, mac: str, domain: str | None = None
) -> dr.DeviceEntry | None:
    """The device with this MAC address, preferably one of ``domain``.

    Every integration can have its own device entry for the same address.
    """
    devices = dr.async_get(hass).async_get_devices(
        connections={(dr.CONNECTION_NETWORK_MAC, mac)}
    )
    for device in devices:
        entry = hass.config_entries.async_get_entry(device.config_entry_id)
        if entry is not None and entry.domain == domain:
            return device
    return devices[0] if devices else None
