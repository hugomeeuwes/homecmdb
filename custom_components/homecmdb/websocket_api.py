"""Websocket API used by the HomeCMDB panel."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)

from .const import DOMAIN
from .inventory import SIGNAL_INVENTORY_UPDATED

DATA_WS_REGISTERED = f"{DOMAIN}_ws_registered"


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register websocket commands once."""
    if hass.data.get(DATA_WS_REGISTERED):
        return
    hass.data[DATA_WS_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_list_inventory)
    websocket_api.async_register_command(hass, ws_subscribe_inventory)
    websocket_api.async_register_command(hass, ws_merge)
    websocket_api.async_register_command(hass, ws_split)
    websocket_api.async_register_command(hass, ws_dismiss)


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
            "suggestions": [
                {"ci_a": s.ci_a, "ci_b": s.ci_b, "reason": s.reason}
                for s in manager.suggestions
            ],
        },
    )


def _run(hass, connection, msg, action) -> None:
    """Run a manager action and answer with its result or an error."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        result = action(manager)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    async_dispatcher_send(hass, SIGNAL_INVENTORY_UPDATED)
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/merge",
        vol.Required("ci_ids"): vol.All([str], vol.Length(min=2)),
    }
)
@websocket_api.require_admin
@callback
def ws_merge(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Merge CIs that are the same physical device."""
    _run(hass, connection, msg, lambda m: {"ci_id": m.async_merge(msg["ci_ids"])})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/split",
        vol.Required("ci_id"): str,
        vol.Required("record_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_split(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Take one source device out of a merged CI (undo a merge)."""
    _run(hass, connection, msg, lambda m: m.async_split(msg["ci_id"], msg["record_id"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/dismiss_suggestion",
        vol.Required("ci_a"): str,
        vol.Required("ci_b"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_dismiss(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Mark two CIs as different devices."""
    _run(hass, connection, msg, lambda m: m.async_dismiss(msg["ci_a"], msg["ci_b"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@websocket_api.require_admin
@callback
def ws_subscribe_inventory(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send an (empty) event whenever the inventory changes.

    The panel then fetches the inventory again, so a change is never sent
    twice in different shapes.
    """

    @callback
    def _forward() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], {}))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(
        hass, SIGNAL_INVENTORY_UPDATED, _forward
    )
    connection.send_result(msg["id"])
