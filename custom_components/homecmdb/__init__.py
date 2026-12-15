"""HomeCMDB: a configuration management database for your home network."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .inventory import InventoryManager
from .websocket_api import async_register_websocket_commands

PLATFORMS: list[Platform] = [Platform.SENSOR]

type HomeCMDBConfigEntry = ConfigEntry[InventoryManager]


async def async_setup_entry(hass: HomeAssistant, entry: HomeCMDBConfigEntry) -> bool:
    """Set up HomeCMDB from a config entry."""
    manager = InventoryManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager
    async_register_websocket_commands(hass)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: HomeCMDBConfigEntry
) -> None:
    """Rebuild when options (e.g. excluded integrations) change."""
    entry.runtime_data.async_rebuild()


async def async_unload_entry(hass: HomeAssistant, entry: HomeCMDBConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.async_shutdown()
        await entry.runtime_data.async_flush()
    return unloaded
