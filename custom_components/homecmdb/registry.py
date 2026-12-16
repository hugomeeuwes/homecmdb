"""Helpers for Home Assistant's registries that work across HA versions."""

from __future__ import annotations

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
