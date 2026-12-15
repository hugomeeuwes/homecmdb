"""Websocket API used by the (upcoming) HomeCMDB panel."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN

DATA_WS_REGISTERED = f"{DOMAIN}_ws_registered"


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register websocket commands once."""
    if hass.data.get(DATA_WS_REGISTERED):
        return
    hass.data[DATA_WS_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_list_inventory)


def _manager(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/inventory"})
@websocket_api.require_admin
@callback
def ws_list_inventory(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return all CIs and relationships."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    connection.send_result(
        msg["id"],
        {
            "cis": [ci.as_dict() for ci in manager.cis.values()],
            "relationships": [
                {
                    "from_ci": r.from_ci,
                    "to_ci": r.to_ci,
                    "type": r.type,
                    "source": r.source,
                }
                for r in manager.relationships
            ],
        },
    )
