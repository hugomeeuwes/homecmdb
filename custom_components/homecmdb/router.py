"""Poll the configured router adapter and feed the inventory."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .adapters import (
    ADAPTERS,
    CONF_VERIFY_SSL,
    AdapterError,
    NetworkSnapshot,
    RouterAdapter,
)
from .const import (
    ADAPTER_NONE,
    CONF_ADAPTER,
    CONF_DISCOVERY_INTERVAL,
    CONF_ROUTER,
    scan_interval,
)

_LOGGER = logging.getLogger(__name__)

PRIVILEGE_CHECK_INTERVAL = timedelta(days=1)


def create_adapter(hass: HomeAssistant, config: dict[str, Any]) -> RouterAdapter:
    """Instantiate the adapter described by a router options dict."""
    adapter_cls = ADAPTERS[config[CONF_ADAPTER]]
    session = async_get_clientsession(
        hass, verify_ssl=config.get(CONF_VERIFY_SSL, True)
    )
    return adapter_cls(session, config)


def router_config(entry: ConfigEntry) -> dict[str, Any] | None:
    """The router options of an entry, or None when no adapter is set."""
    config = entry.options.get(CONF_ROUTER)
    if not config or config.get(CONF_ADAPTER, ADAPTER_NONE) not in ADAPTERS:
        return None
    return config


class RouterCoordinator(DataUpdateCoordinator[NetworkSnapshot]):
    """Fetches a network snapshot from the router at a fixed interval."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, adapter: RouterAdapter
    ) -> None:
        """Initialise the coordinator; no interval means only on demand."""
        seconds = scan_interval(entry.options, CONF_DISCOVERY_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"HomeCMDB {adapter.name}",
            update_interval=timedelta(seconds=seconds) if seconds else None,
        )
        self.adapter = adapter
        #: Rights of the API key that HomeCMDB does not need (checked daily).
        self.excess_privileges: list[str] = []
        self._privileges_checked: datetime | None = None

    async def _async_update_data(self) -> NetworkSnapshot:
        try:
            snapshot = await self.adapter.async_get_snapshot()
        except AdapterError as err:
            raise UpdateFailed(f"{self.adapter.name}: {err}") from err
        now = dt_util.utcnow()
        if (
            self._privileges_checked is None
            or now - self._privileges_checked > PRIVILEGE_CHECK_INTERVAL
        ):
            self._privileges_checked = now
            try:
                self.excess_privileges = await self.adapter.async_excess_privileges()
            except Exception:
                _LOGGER.debug("Could not check the router key's rights", exc_info=True)
        return snapshot
