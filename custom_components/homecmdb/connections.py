"""Poll the configured connections (Proxmox VE, switches, ...).

Each connection is one device HomeCMDB may log in on, stored in the
options as ``{"id", "adapter", ...settings}``. A coordinator per connection
polls at the discovery interval; a failing connection only means no extra
data from that device until it is reachable again.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .adapters import (
    CONF_VERIFY_SSL,
    CONNECTION_ADAPTERS,
    AdapterAuthError,
    AdapterError,
)
from .adapters.devices import DeviceAdapter, DeviceData
from .const import (
    CONF_ADAPTER,
    CONF_CONNECTIONS,
    CONF_DISCOVERY_INTERVAL,
    scan_interval,
)

_LOGGER = logging.getLogger(__name__)

#: After a refused login, wait this long before trying again, so a wrong
#: password does not lock the account (switches block after a few tries).
AUTH_BACKOFF = timedelta(hours=1)


def create_connection_adapter(
    hass: HomeAssistant, config: dict[str, Any]
) -> DeviceAdapter:
    """Instantiate the adapter of a connection's options."""
    adapter_cls = CONNECTION_ADAPTERS[config[CONF_ADAPTER]]
    session = async_get_clientsession(
        hass, verify_ssl=config.get(CONF_VERIFY_SSL, True)
    )
    return adapter_cls(session, config)


def connection_configs(entry: ConfigEntry) -> list[dict[str, Any]]:
    """The connections of an entry with a known adapter."""
    return [
        c
        for c in entry.options.get(CONF_CONNECTIONS) or []
        if isinstance(c, dict) and c.get(CONF_ADAPTER) in CONNECTION_ADAPTERS
    ]


class ConnectionCoordinator(DataUpdateCoordinator[DeviceData]):
    """Reads one connection at the discovery interval."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        connection_id: str,
        adapter: DeviceAdapter,
    ) -> None:
        """Initialise; no interval means only with "Scan now"."""
        seconds = scan_interval(entry.options, CONF_DISCOVERY_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"HomeCMDB {adapter.name} {adapter.host}",
            update_interval=timedelta(seconds=seconds) if seconds else None,
        )
        self.connection_id = connection_id
        self.adapter = adapter
        self._auth_failed_at = None

    async def _async_update_data(self) -> DeviceData:
        now = dt_util.utcnow()
        if self._auth_failed_at and now - self._auth_failed_at < AUTH_BACKOFF:
            raise UpdateFailed(
                f"{self.adapter.name}: login was refused; next try after "
                f"{(self._auth_failed_at + AUTH_BACKOFF).isoformat()}"
            )
        try:
            data = await self.adapter.async_get_data()
        except AdapterAuthError as err:
            if getattr(err, "code", "rejected") in ("rejected", "blocked"):
                self._auth_failed_at = now
            raise UpdateFailed(f"{self.adapter.name}: {err}") from err
        except AdapterError as err:
            raise UpdateFailed(f"{self.adapter.name}: {err}") from err
        self._auth_failed_at = None
        return data
