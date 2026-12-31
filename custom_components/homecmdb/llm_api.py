"""HomeCMDB for AI assistants, through Home Assistant's LLM API.

Registers a read-only LLM API "HomeCMDB". Any AI that Home Assistant lets
use an LLM API can then ask about devices and problems: a conversation
agent (choose "HomeCMDB" under "Control Home Assistant"), or an outside AI
app through Home Assistant's own MCP server integration (choose "HomeCMDB"
there). The tools only read; nothing can be changed through them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

try:  # Home Assistant 2026.12+ describes tool parameters with probatio
    import probatio as vol
except ImportError:  # older: voluptuous (same API)
    import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.util.json import JsonObjectType

from .const import DOMAIN
from .investigate import build_brief, runbook

if TYPE_CHECKING:
    from .inventory import InventoryManager

API_ID = DOMAIN
API_NAME = "HomeCMDB (read only)"
MAX_RESULTS = 50

PROMPT = (
    "HomeCMDB is the inventory of the devices in this home network (a CMDB): "
    "every device, its addresses, how it is connected, and the problems "
    "found (offline, IP conflicts, updates, vulnerabilities, ...). Use the "
    "homecmdb tools to look things up; they only read. Problems have a key; "
    "homecmdb_investigate_problem gives the full context of one problem."
)


def _manager(hass: HomeAssistant) -> InventoryManager | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


def _ci_summary(manager: InventoryManager, ci: Any) -> dict[str, Any]:
    out = {
        "id": ci.ci_id,
        "name": ci.name,
        "class": ci.ci_class,
        "manufacturer": ci.manufacturer,
        "model": ci.model,
        "area": ci.area,
        "ip": ci.ip_addresses[:4],
        "mac": [i.address for i in ci.interfaces if i.kind == "mac"][:2],
        "hostname": ci.hostname,
        "online": ci.online,
        "run_state": ci.run_state,
        "last_seen": ci.last_seen,
    }
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _problem_summary(manager: InventoryManager, problem: Any) -> dict[str, Any]:
    cis = manager.cis
    return {
        "key": problem.key,
        "rule": problem.rule,
        "severity": problem.severity,
        "priority": problem.priority,
        "status": problem.status,
        "since": problem.since,
        "devices": [cis[c].name for c in problem.ci_ids if c in cis],
    }


# Newer Home Assistant versions let tools say they only read, so the MCP
# server's "Read-only" option keeps them.
_ANNOTATIONS = (
    {
        "annotations": llm.ToolAnnotations(
            read_only=True, destructive=False, idempotent=True, open_world=False
        )
    }
    if hasattr(llm, "ToolAnnotations")
    else {}
)


class _Tool(llm.Tool):
    """A HomeCMDB tool: finds the manager, answers an error when not loaded."""

    integration = DOMAIN
    if _ANNOTATIONS:
        annotations = _ANNOTATIONS["annotations"]

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        """Run the tool."""
        manager = _manager(hass)
        if manager is None:
            return llm.ToolResult(data={"error": "HomeCMDB is not loaded"})
        return llm.ToolResult(data=self.run(manager, tool_input.tool_args, hass))

    def run(
        self, manager: InventoryManager, args: dict[str, Any], hass: HomeAssistant
    ) -> JsonObjectType:
        """The answer of the tool."""
        raise NotImplementedError


class ListProblemsTool(_Tool):
    """Open problems, most important first."""

    name = "homecmdb_list_problems"
    description = (
        "List the problems HomeCMDB found in the home network, most important "
        "first. Optionally only those of devices whose name contains a text."
    )
    parameters = vol.Schema(
        {
            vol.Optional("device", description="Part of a device name"): str,
            vol.Optional(
                "include_ignored",
                description="Also problems the user ignored or that are in maintenance",
            ): bool,
        }
    )

    def run(self, manager, args, hass):
        text = str(args.get("device") or "").lower()
        problems = sorted(
            manager.problems.problems.values(),
            key=lambda p: (-p.priority, p.since),
        )
        found = []
        for problem in problems:
            if problem.status != "open" and not args.get("include_ignored"):
                continue
            item = _problem_summary(manager, problem)
            if text and not any(text in d.lower() for d in item["devices"]):
                continue
            found.append(item)
        return {"count": len(found), "problems": found[:MAX_RESULTS]}


class InvestigateProblemTool(_Tool):
    """Everything known about one problem."""

    name = "homecmdb_investigate_problem"
    description = (
        "Full context of one problem (by its key): the device, what it depends "
        "on, recent changes, earlier problems and the usual checks."
    )
    parameters = vol.Schema({vol.Required("key", description="Problem key"): str})

    def run(self, manager, args, hass):
        key = str(args["key"])
        problem = manager.problems.problems.get(key)
        if problem is None:
            return {"error": f"Unknown problem {key}"}
        language = hass.config.language or "en"
        return {
            "problem": _problem_summary(manager, problem),
            "details": problem.details,
            "context": build_brief(manager, key, language),
            "checks": runbook(problem.rule, language),
        }


class FindDevicesTool(_Tool):
    """Devices by name, address, model, ..."""

    name = "homecmdb_find_devices"
    description = (
        "Find devices in the inventory by part of their name, IP address, MAC "
        "address, hostname, manufacturer, model, area or class."
    )
    parameters = vol.Schema(
        {vol.Required("query", description="Text to look for"): str}
    )

    def run(self, manager, args, hass):
        query = str(args["query"]).strip().lower()
        found = []
        for ci in manager.cis.values():
            if ci.stale:
                continue
            values = [
                ci.name,
                ci.hostname,
                ci.manufacturer,
                ci.model,
                ci.area,
                ci.ci_class,
                *ci.ip_addresses,
                *(i.address for i in ci.interfaces),
            ]
            if any(query in str(v).lower() for v in values if v):
                found.append(_ci_summary(manager, ci))
        found.sort(key=lambda c: c["name"].lower())
        return {"count": len(found), "devices": found[:MAX_RESULTS]}


class DeviceDetailsTool(_Tool):
    """One device with its relations and problems."""

    name = "homecmdb_get_device"
    description = (
        "Details of one device (by id from homecmdb_find_devices): firmware, "
        "connections, what it depends on and what depends on it, its problems "
        "and recent changes."
    )
    parameters = vol.Schema({vol.Required("id", description="Device id"): str})

    def run(self, manager, args, hass):
        ci = manager.cis.get(str(args["id"]))
        if ci is None:
            return {"error": "Unknown device id; use homecmdb_find_devices"}
        cis = manager.cis
        out = _ci_summary(manager, ci)
        extra = {
            "firmware": ci.firmware,
            "integrations": ci.integrations,
            "connection": ci.connection_type,
            "wifi_band": ci.wifi_band,
            "access_point": cis[ci.access_point].name
            if ci.access_point in cis
            else None,
            "switch_port": ci.switch_port,
            "transport": ci.transport,
            "notes": ci.notes,
            "warranty_until": ci.warranty_until,
        }
        out.update({k: v for k, v in extra.items() if v not in (None, "", [])})
        out["depends_on"] = [
            f"{r.type} {cis[r.to_ci].name}"
            for r in manager.relationships
            if r.from_ci == ci.ci_id and r.to_ci in cis
        ]
        out["used_by"] = [
            f"{cis[r.from_ci].name} {r.type}"
            for r in manager.relationships
            if r.to_ci == ci.ci_id and r.from_ci in cis
        ][:MAX_RESULTS]
        out["problems"] = [
            _problem_summary(manager, p)
            for p in manager.problems.problems.values()
            if ci.ci_id in p.ci_ids
        ]
        out["recent_changes"] = [
            f"{c['ts'][:16]} {c['field']}: {c['old']} -> {c['new']}"
            for c in manager.changes.as_list(ci.ci_id, limit=10)
        ]
        return out


class HomeCmdbAPI(llm.API):
    """Read-only HomeCMDB tools for AI assistants."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialise."""
        super().__init__(hass=hass, id=API_ID, name=API_NAME)

    async def async_get_api_instance(
        self, llm_context: llm.LLMContext
    ) -> llm.APIInstance:
        """The tools and the prompt."""
        return llm.APIInstance(
            api=self,
            api_prompt=PROMPT,
            llm_context=llm_context,
            tools=[
                ListProblemsTool(),
                InvestigateProblemTool(),
                FindDevicesTool(),
                DeviceDetailsTool(),
            ],
        )


def async_register(hass: HomeAssistant) -> Any:
    """Register the API; returns the function that removes it again."""
    try:
        return llm.async_register_api(hass, HomeCmdbAPI(hass))
    except HomeAssistantError:  # still registered (reload)
        return lambda: None
