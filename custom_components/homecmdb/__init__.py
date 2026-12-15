"""HomeCMDB: a configuration management database for your home network."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback

from .inventory import InventoryManager
from .panel import async_register_panel, async_unregister_panel
from .problems import ProblemManager
from .router import RouterCoordinator, create_adapter, router_config
from .websocket_api import async_register_websocket_commands

PLATFORMS: list[Platform] = [Platform.SENSOR]

type HomeCMDBConfigEntry = ConfigEntry[InventoryManager]


async def async_setup_entry(hass: HomeAssistant, entry: HomeCMDBConfigEntry) -> bool:
    """Set up HomeCMDB from a config entry."""
    manager = InventoryManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager

    if (config := router_config(entry)) is not None:
        # The inventory works without the router: a failing router only
        # means no network data until it is reachable again.
        coordinator = RouterCoordinator(hass, entry, create_adapter(hass, config))
        manager.router = coordinator

        @callback
        def _on_router_update() -> None:
            if coordinator.last_update_success:
                manager.async_set_network(coordinator.data)

        entry.async_on_unload(coordinator.async_add_listener(_on_router_update))
        await coordinator.async_refresh()
    problems = ProblemManager(hass, manager)
    await problems.async_setup()
    manager.problems = problems
    async_register_websocket_commands(hass)
    await async_register_panel(hass)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: HomeCMDBConfigEntry
) -> None:
    """Reload when options (sources, router) change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HomeCMDBConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        async_unregister_panel(hass)
        manager = entry.runtime_data
        manager.problems.async_shutdown()
        await manager.problems.async_flush()
        manager.async_shutdown()
        await manager.async_flush()
    return unloaded
