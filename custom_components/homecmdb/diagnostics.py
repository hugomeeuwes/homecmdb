"""Diagnostics: what HomeCMDB read from its router and connections.

Download via Settings > Devices & services > HomeCMDB > ⋮ > Download
diagnostics. Secrets (keys, tokens, passwords) are left out.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import HomeCMDBConfigEntry

TO_REDACT = {"api_key", "api_secret", "token_secret", "password", "nvd_api_key"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HomeCMDBConfigEntry
) -> dict[str, Any]:
    """Options, connection results and a summary of the inventory."""
    manager = entry.runtime_data
    connections: dict[str, Any] = {}
    for conn_id, coordinator in manager.connections.items():
        data = coordinator.data
        connections[conn_id] = {
            "adapter": coordinator.adapter.adapter_type,
            "host": coordinator.adapter.host,
            "last_update_success": coordinator.last_update_success,
            "last_error": str(
                getattr(coordinator.last_exception, "__cause__", None)
                or coordinator.last_exception
                or ""
            ),
            "data": asdict(data) if data is not None else None,
        }
    cis = manager.cis.values()
    by_class: dict[str, int] = {}
    for ci in cis:
        by_class[ci.ci_class] = by_class.get(ci.ci_class, 0) + 1
    router = manager.router
    return {
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "router": {
            "adapter": router.adapter.adapter_type if router else None,
            "last_update_success": router.last_update_success if router else None,
            "clients": len(router.data.clients) if router and router.data else 0,
        },
        "connections": connections,
        "inventory": {
            "cis": len(manager.cis),
            "by_class": by_class,
            "relationships": len(manager.relationships),
            "from_connections": [
                {
                    "name": ci.name,
                    "class": ci.ci_class,
                    "interfaces": [asdict(i) for i in ci.interfaces],
                }
                for ci in cis
                if ci.connection
            ],
        },
    }
