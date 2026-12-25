"""HomeCMDB: a configuration management database for your home network."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import llm_api
from .api import async_register_api
from .backup import BackupManager
from .backup import async_register_views as async_register_backup_views
from .certs import SIGNAL_CERTS_UPDATED, CertChecker
from .connections import (
    ConnectionCoordinator,
    connection_configs,
    create_connection_adapter,
)
from .const import (
    CONF_CERTS_ENABLED,
    CONF_CVE_ENABLED,
    CONF_EOL_ENABLED,
    CONF_FIRMWARE_LOOKUP_ENABLED,
    CONF_IMAGE_UPDATES_ENABLED,
    CONF_MESH_ENABLED,
    CONF_NVD_API_KEY,
    CONF_PORT_SCAN_ENABLED,
    CONF_REPORT_ENABLED,
)
from .cve import SIGNAL_CVE_UPDATED, CveChecker
from .inventory import InventoryManager
from .manuals import async_register_views
from .mesh import Zigbee2MqttMesh
from .outdated import OutdatedChecker
from .panel import async_register_panel, async_unregister_panel
from .port_scan import PortScanner
from .problems import ProblemManager
from .report import WeeklyReport
from .router import RouterCoordinator, create_adapter, router_config
from .together import TogetherChecker
from .websocket_api import async_register_websocket_commands

PLATFORMS: list[Platform] = [Platform.SENSOR]

type HomeCMDBConfigEntry = ConfigEntry[InventoryManager]


async def async_setup_entry(hass: HomeAssistant, entry: HomeCMDBConfigEntry) -> bool:
    """Set up HomeCMDB from a config entry."""
    manager = InventoryManager(hass, entry)
    images = bool(entry.options.get(CONF_IMAGE_UPDATES_ENABLED))
    eol = bool(entry.options.get(CONF_EOL_ENABLED))
    firmware = bool(entry.options.get(CONF_FIRMWARE_LOOKUP_ENABLED))
    if images or eol or firmware:
        # Before the first rebuild, so cached results show right away.
        manager.outdated = OutdatedChecker(
            hass, manager, images=images, eol=eol, firmware=firmware
        )
        await manager.outdated.async_setup()
    # The button always works; scanning by itself is off by default.
    manager.port_scanner = PortScanner(
        hass, manager, automatic=bool(entry.options.get(CONF_PORT_SCAN_ENABLED))
    )
    await manager.port_scanner.async_setup()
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
    if entry.options.get(CONF_MESH_ENABLED, True):
        z2m = Zigbee2MqttMesh(hass, manager.async_schedule_rebuild)
        await z2m.async_setup()
        manager.z2m_mesh = z2m
        entry.async_on_unload(z2m.async_shutdown)
    for config in connection_configs(entry):
        conn = ConnectionCoordinator(
            hass, entry, config["id"], create_connection_adapter(hass, config)
        )
        manager.connections[config["id"]] = conn
        entry.async_on_unload(conn.async_add_listener(manager.async_connection_updated))
        await conn.async_refresh()
    if manager.connections:
        manager.async_rebuild()
    manager.cve = None
    if entry.options.get(CONF_CVE_ENABLED):
        checker = CveChecker(hass, manager, entry.options.get(CONF_NVD_API_KEY))
        await checker.async_setup()
        manager.cve = checker
    manager.certs = None
    if entry.options.get(CONF_CERTS_ENABLED, True):
        certs = CertChecker(hass, manager)
        certs.async_setup()
        manager.certs = certs
    together = TogetherChecker(hass, manager)
    together.async_setup()
    manager.together = together
    entry.async_on_unload(together.async_shutdown)
    problems = ProblemManager(hass, manager)
    await problems.async_setup()
    manager.problems = problems
    if manager.cve is not None:
        entry.async_on_unload(
            async_dispatcher_connect(hass, SIGNAL_CVE_UPDATED, problems.async_evaluate)
        )
    if manager.certs is not None:
        entry.async_on_unload(
            async_dispatcher_connect(
                hass, SIGNAL_CERTS_UPDATED, problems.async_evaluate
            )
        )
    backups = BackupManager(hass, manager)
    backups.async_setup()
    manager.backups = backups
    manager.report = None
    if entry.options.get(CONF_REPORT_ENABLED, True):
        report = WeeklyReport(hass, manager)
        await report.async_setup()
        manager.report = report
    async_register_websocket_commands(hass)
    async_register_views(hass)
    async_register_api(hass)
    async_register_backup_views(hass)
    await async_register_panel(hass)
    # Read-only tools for AI assistants (Assist, HA's MCP server).
    entry.async_on_unload(llm_api.async_register(hass))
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
        manager.backups.async_shutdown()
        if manager.report is not None:
            manager.report.async_shutdown()
        manager.problems.async_shutdown()
        await manager.problems.async_flush()
        if manager.certs is not None:
            manager.certs.async_shutdown()
        if manager.outdated is not None:
            manager.outdated.async_shutdown()
        if manager.cve is not None:
            manager.cve.async_shutdown()
            await manager.cve.async_flush()
        await manager.port_scanner.async_shutdown()
        manager.async_shutdown()
        await manager.async_flush()
    return unloaded
