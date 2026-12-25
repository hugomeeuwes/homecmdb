"""Websocket API used by the HomeCMDB panel."""

from __future__ import annotations

import base64
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.util import dt as dt_util

from .backup import BackupError, async_restore
from .const import (
    CI_CLASSES,
    CONF_IPAM_ENABLED,
    CONF_IPAM_SUBNETS,
    DOMAIN,
    MANUAL_REL_TYPES,
)
from .cve import SIGNAL_CVE_UPDATED
from .export import build_sheets, to_csv, to_xlsx
from .inventory import OVERRIDABLE_FIELDS, SIGNAL_INVENTORY_UPDATED
from .investigate import ai_agents, async_investigate
from .ipam import build_ipam, parse_subnets
from .problems import (
    SCOPE_EXCEPTION,
    SCOPE_ONCE,
    SCOPE_VERSION,
    SIGNAL_PROBLEMS_UPDATED,
)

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
    websocket_api.async_register_command(hass, ws_scan)
    websocket_api.async_register_command(hass, ws_rediscover)
    websocket_api.async_register_command(hass, ws_port_scan)
    websocket_api.async_register_command(hass, ws_port_scan_dismiss)
    websocket_api.async_register_command(hass, ws_split)
    websocket_api.async_register_command(hass, ws_dismiss)
    websocket_api.async_register_command(hass, ws_problems)
    websocket_api.async_register_command(hass, ws_problem_history)
    websocket_api.async_register_command(hass, ws_changes)
    websocket_api.async_register_command(hass, ws_ignore_problem)
    websocket_api.async_register_command(hass, ws_unignore_problem)
    websocket_api.async_register_command(hass, ws_delete_exception)
    websocket_api.async_register_command(hass, ws_add_maintenance)
    websocket_api.async_register_command(hass, ws_ai_agents)
    websocket_api.async_register_command(hass, ws_investigate)
    websocket_api.async_register_command(hass, ws_delete_maintenance)
    websocket_api.async_register_command(hass, ws_export)
    websocket_api.async_register_command(hass, ws_add_manual)
    websocket_api.async_register_command(hass, ws_remove_manual)
    websocket_api.async_register_command(hass, ws_remove_gone)
    websocket_api.async_register_command(hass, ws_set_overrides)
    websocket_api.async_register_command(hass, ws_set_class_icon)
    websocket_api.async_register_command(hass, ws_add_relation)
    websocket_api.async_register_command(hass, ws_remove_relation)
    websocket_api.async_register_command(hass, ws_cve_status)
    websocket_api.async_register_command(hass, ws_cve_set_cpe)
    websocket_api.async_register_command(hass, ws_cve_check)
    websocket_api.async_register_command(hass, ws_cve_search)
    websocket_api.async_register_command(hass, ws_ipam)
    websocket_api.async_register_command(hass, ws_certs)
    websocket_api.async_register_command(hass, ws_certs_check)
    websocket_api.async_register_command(hass, ws_backups)
    websocket_api.async_register_command(hass, ws_backup_create)
    websocket_api.async_register_command(hass, ws_backup_delete)
    websocket_api.async_register_command(hass, ws_backup_restore)
    websocket_api.async_register_command(hass, ws_report)
    websocket_api.async_register_command(hass, ws_report_create)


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
                {
                    "ci_a": s.ci_a,
                    "ci_b": s.ci_b,
                    "reason": s.reason,
                    "detail": s.detail,
                }
                for s in manager.suggestions
            ],
            "class_icons": manager.class_icons,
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


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/scan"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_scan(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Scan now: discovery (router, wifi, registries), then the problem rules."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    await manager.async_scan()
    manager.problems.async_evaluate()
    router = manager.router
    connection.send_result(
        msg["id"],
        {"router_ok": None if router is None else router.last_update_success},
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/rediscover", vol.Required("ci_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_rediscover(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Discover one item again: sources, reachability, certificate."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        result = await manager.async_rediscover(msg["ci_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    manager.problems.async_evaluate()
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/port_scan", vol.Required("ci_id"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_port_scan(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Try the usual ports of one item; what is open and what that points to."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        result = await manager.port_scanner.async_scan(msg["ci_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "not_possible", str(err))
        return
    manager.async_rebuild()  # the panel reads the item again right after this
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/port_scan/dismiss", vol.Required("ci_id"): str}
)
@websocket_api.require_admin
@callback
def ws_port_scan_dismiss(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Turn down what the port scan of an item suggests."""

    def dismiss(manager) -> None:
        manager.port_scanner.dismiss(msg["ci_id"])
        manager.async_rebuild()

    _run(hass, connection, msg, dismiss)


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

    unsubs = [
        async_dispatcher_connect(hass, signal, _forward)
        for signal in (
            SIGNAL_INVENTORY_UPDATED,
            SIGNAL_PROBLEMS_UPDATED,
            SIGNAL_CVE_UPDATED,
        )
    ]

    @callback
    def _unsubscribe() -> None:
        for unsub in unsubs:
            unsub()

    connection.subscriptions[msg["id"]] = _unsubscribe
    connection.send_result(msg["id"])


def _run_problems(hass, connection, msg, action) -> None:
    """Run a problem-manager action and answer with its result or an error."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        result = action(manager.problems)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/problems"})
@websocket_api.require_admin
@callback
def ws_problems(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return detected problems and exception rules."""
    _run_problems(hass, connection, msg, lambda p: p.as_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/changes",
        vol.Optional("ci_id"): str,
        vol.Optional("limit", default=200): vol.All(int, vol.Range(min=1, max=1000)),
    }
)
@websocket_api.require_admin
@callback
def ws_changes(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return what changed per CI (IP, MAC, firmware, room...), newest first."""
    if (manager := _manager(hass)) is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    log = manager.changes
    connection.send_result(
        msg["id"],
        {
            "enabled": log.enabled,
            "days": log.days,
            "entries": log.as_list(msg.get("ci_id"), msg["limit"]),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/history",
        vol.Optional("ci_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_problem_history(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return when problems opened and closed, newest first."""
    _run_problems(
        hass,
        connection,
        msg,
        lambda p: {
            "enabled": p.history.enabled,
            "days": p.history.days,
            "entries": p.history.as_list(msg.get("ci_id")),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/ignore",
        vol.Required("key"): str,
        vol.Required("scope"): vol.In([SCOPE_ONCE, SCOPE_EXCEPTION, SCOPE_VERSION]),
        vol.Optional("reason", default=""): str,
        vol.Optional("ci_id"): str,
        vol.Optional("until"): vol.Any(str, None),
        # Exceptions only: a weekly schedule and/or an entity state.
        vol.Optional("days"): [vol.All(int, vol.Range(min=0, max=6))],
        vol.Optional("from"): str,
        vol.Optional("to"): str,
        vol.Optional("entity_id"): str,
        vol.Optional("state"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_ignore_problem(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Ignore a problem once, or always for this device and problem type."""
    _run_problems(
        hass,
        connection,
        msg,
        lambda p: p.async_ignore(
            msg["key"],
            msg["scope"],
            msg["reason"],
            ci_id=msg.get("ci_id"),
            until=msg.get("until") or None,
            conditions={
                k: msg[k]
                for k in ("days", "from", "to", "entity_id", "state")
                if msg.get(k) not in (None, "", [])
            },
        ),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/maintenance/add",
        vol.Optional("name", default=""): str,
        vol.Optional("start"): str,
        vol.Optional("end"): str,
        vol.Optional("days"): [vol.All(int, vol.Range(min=0, max=6))],
        vol.Optional("from"): str,
        vol.Optional("to"): str,
        vol.Optional("ci_ids"): [str],
    }
)
@websocket_api.require_admin
@callback
def ws_add_maintenance(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Add a maintenance window (once and/or weekly)."""
    window = {k: v for k, v in msg.items() if k not in ("type", "id")}
    _run_problems(hass, connection, msg, lambda p: p.async_add_maintenance(window))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/maintenance/delete",
        vol.Required("window_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_delete_maintenance(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove a maintenance window."""
    _run_problems(
        hass, connection, msg, lambda p: p.async_delete_maintenance(msg["window_id"])
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/problems/unignore", vol.Required("key"): str}
)
@websocket_api.require_admin
@callback
def ws_unignore_problem(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Stop ignoring a problem that was ignored once."""
    _run_problems(hass, connection, msg, lambda p: p.async_unignore(msg["key"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/delete_exception",
        vol.Required("exception_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_delete_exception(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove an exception rule."""
    _run_problems(
        hass, connection, msg, lambda p: p.async_delete_exception(msg["exception_id"])
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/export",
        vol.Required("format"): vol.In(["xlsx", "csv"]),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_export(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Export CIs, relationships, problems and exceptions.

    xlsx: one workbook with a tab each. csv: the CI list only.
    """
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    sheets = build_sheets(manager)
    stamp = dt_util.now().strftime("%Y%m%d-%H%M")
    if msg["format"] == "csv":
        _, columns, rows = sheets[0]
        data = to_csv(columns, rows).encode()
        mime = "text/csv"
    else:
        data = await hass.async_add_executor_job(to_xlsx, sheets)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    connection.send_result(
        msg["id"],
        {
            "filename": f"homecmdb-{stamp}.{msg['format']}",
            "mime": mime,
            "data": base64.b64encode(data).decode(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/add_manual",
        vol.Required("name"): str,
        vol.Required("ci_class"): vol.In(CI_CLASSES),
        vol.Optional("ip"): vol.Any(str, None),
        vol.Optional("mac"): vol.Any(str, None),
        vol.Optional("manufacturer"): vol.Any(str, None),
        vol.Optional("model"): vol.Any(str, None),
        vol.Optional("area"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@callback
def ws_add_manual(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Register a device by hand."""
    fields = {k: msg.get(k) for k in ("manufacturer", "model", "area")}
    _run(
        hass,
        connection,
        msg,
        lambda m: {
            "ci_id": m.async_add_manual(
                msg["name"], msg["ci_class"], msg.get("ip"), msg.get("mac"), **fields
            )
        },
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/remove_manual", vol.Required("ci_id"): str}
)
@websocket_api.require_admin
@callback
def ws_remove_manual(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete a device that was added by hand."""
    _run(hass, connection, msg, lambda m: m.async_remove_manual(msg["ci_id"]))


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/remove_gone", vol.Required("ci_id"): str}
)
@websocket_api.require_admin
@callback
def ws_remove_gone(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete an item that is gone from Home Assistant and the network."""
    _run(hass, connection, msg, lambda m: m.async_remove_gone(msg["ci_id"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_overrides",
        vol.Required("ci_id"): str,
        vol.Required("values"): {
            vol.In(OVERRIDABLE_FIELDS | {"ip"}): vol.Any(str, None)
        },
    }
)
@websocket_api.require_admin
@callback
def ws_set_overrides(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Change fields of a CI by hand; None or "" goes back to automatic."""
    _run(
        hass,
        connection,
        msg,
        lambda m: m.async_set_overrides(msg["ci_id"], msg["values"]),
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/set_class_icon",
        vol.Required("ci_class"): str,
        vol.Required("icon"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@callback
def ws_set_class_icon(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Map icon for all CIs of a class; None or "" goes back to built-in."""
    _run(
        hass,
        connection,
        msg,
        lambda m: m.async_set_class_icon(msg["ci_class"], msg["icon"]),
    )


_RELATION_SCHEMA = {
    vol.Required("from_ci"): str,
    vol.Required("rel_type"): vol.In(MANUAL_REL_TYPES),
    vol.Required("to_ci"): str,
}


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/add_relation", **_RELATION_SCHEMA}
)
@websocket_api.require_admin
@callback
def ws_add_relation(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Add a relation by hand."""
    _run(
        hass,
        connection,
        msg,
        lambda m: m.async_add_relation(msg["from_ci"], msg["rel_type"], msg["to_ci"]),
    )


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/remove_relation", **_RELATION_SCHEMA}
)
@websocket_api.require_admin
@callback
def ws_remove_relation(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Remove a relation that was added by hand."""
    _run(
        hass,
        connection,
        msg,
        lambda m: m.async_remove_relation(
            msg["from_ci"], msg["rel_type"], msg["to_ci"]
        ),
    )


def _cve(hass: HomeAssistant, connection, msg) -> Any:
    manager = _manager(hass)
    checker = manager.cve if manager is not None else None
    if checker is None:
        connection.send_error(
            msg["id"], "not_enabled", "The vulnerability check is switched off"
        )
    return checker


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cve/status"})
@websocket_api.require_admin
@callback
def ws_cve_status(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Vulnerability check: state, CPE per CI and CVEs found."""
    manager = _manager(hass)
    if manager is None or manager.cve is None:
        connection.send_result(msg["id"], {"enabled": False})
        return
    connection.send_result(msg["id"], {"enabled": True, **manager.cve.status()})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/cve/set_cpe",
        vol.Required("ci_id"): str,
        vol.Optional("cpe"): vol.Any(str, None),
        vol.Optional("not_applicable", default=False): bool,
    }
)
@websocket_api.require_admin
@callback
def ws_cve_set_cpe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Set or clear the CPE product of a CI by hand."""
    if (checker := _cve(hass, connection, msg)) is None:
        return
    try:
        checker.async_set_cpe(
            msg["ci_id"], msg.get("cpe"), msg.get("not_applicable", False)
        )
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_cpe", str(err))
        return
    checker.async_start()
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/cve/search",
        vol.Required("query"): str,
        vol.Optional("ci_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_cve_search(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Search NVD products by hand (words or a CPE pattern)."""
    if (checker := _cve(hass, connection, msg)) is None:
        return
    try:
        result = await checker.async_search(msg["query"], msg.get("ci_id"))
    except ValueError as err:
        connection.send_error(msg["id"], "search_failed", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/cve/check"})
@websocket_api.require_admin
@callback
def ws_cve_check(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Run the vulnerability check now (in the background)."""
    if (checker := _cve(hass, connection, msg)) is None:
        return
    checker.async_start(retry_not_found=True)
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/ipam"})
@websocket_api.require_admin
@callback
def ws_ipam(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """IP overview: addresses per subnet, free blocks, conflicts."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    options = manager.entry.options
    if not options.get(CONF_IPAM_ENABLED, True):
        connection.send_result(msg["id"], {"enabled": False})
        return
    problems = getattr(manager, "problems", None)
    conflicts = {
        p.details["ip"]
        for p in (problems.problems.values() if problems is not None else ())
        if p.rule == "ip_conflict" and p.details.get("ip")
    }
    connection.send_result(
        msg["id"],
        {
            "enabled": True,
            "router": manager.network is not None,
            "subnets": build_ipam(
                manager.cis,
                manager.network,
                subnets=parse_subnets(options.get(CONF_IPAM_SUBNETS)),
                conflicts=conflicts,
            ),
        },
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/certs"})
@websocket_api.require_admin
@callback
def ws_certs(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Certificate watch: certificate per CI with an https web address."""
    manager = _manager(hass)
    checker = getattr(manager, "certs", None) if manager is not None else None
    if checker is None:
        connection.send_result(msg["id"], {"enabled": False})
        return
    connection.send_result(msg["id"], {"enabled": True, **checker.as_dict()})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/certs/check"})
@websocket_api.require_admin
@callback
def ws_certs_check(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Check the certificates now (in the background)."""
    manager = _manager(hass)
    checker = getattr(manager, "certs", None) if manager is not None else None
    if checker is None:
        connection.send_error(
            msg["id"], "not_enabled", "The certificate watch is switched off"
        )
        return
    checker.async_start()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/backups"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backups(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Back-ups on disk and the schedule."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    connection.send_result(msg["id"], await manager.backups.async_as_dict())


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/backup/create"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backup_create(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Make a back-up now."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        name = await manager.backups.async_create()
    except OSError as err:
        connection.send_error(msg["id"], "backup_failed", str(err))
        return
    connection.send_result(msg["id"], {"name": name})


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/backup/delete", vol.Required("name"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backup_delete(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete one back-up."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        await manager.backups.async_delete(msg["name"])
    except (BackupError, OSError) as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/backup/restore", vol.Required("name"): str}
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backup_restore(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Restore a back-up (HomeCMDB is reloaded)."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        await async_restore(hass, entries[0], msg["name"])
    except (BackupError, OSError) as err:
        connection.send_error(msg["id"], "restore_failed", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/report"})
@websocket_api.require_admin
@callback
def ws_report(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The last weekly report."""
    manager = _manager(hass)
    report = getattr(manager, "report", None) if manager is not None else None
    if report is None:
        connection.send_result(msg["id"], {"enabled": False})
        return
    connection.send_result(
        msg["id"],
        {"enabled": True, "day": report.day, "hour": report.hour, "last": report.last},
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/report/create",
        vol.Optional("notify", default=False): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_report_create(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Make the weekly report now."""
    manager = _manager(hass)
    report = getattr(manager, "report", None) if manager is not None else None
    if report is None:
        connection.send_error(msg["id"], "not_enabled", "The weekly report is off")
        return
    connection.send_result(msg["id"], await report.async_generate(notify=msg["notify"]))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/ai/agents"})
@websocket_api.require_admin
@callback
def ws_ai_agents(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """AI Task entities and conversation agents that can investigate."""
    connection.send_result(msg["id"], {"agents": ai_agents(hass)})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/problems/investigate",
        vol.Required("key"): str,
        vol.Optional("agent"): vol.Any(str, None),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_investigate(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Checklist for a problem, and an AI's analysis when an agent is given."""
    manager = _manager(hass)
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", "HomeCMDB is not loaded")
        return
    try:
        result = await async_investigate(hass, manager, msg["key"], msg.get("agent"))
    except ValueError as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], result)
