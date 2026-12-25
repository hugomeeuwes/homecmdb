"""Investigate a problem: a checklist per rule, optionally with an AI.

Works with any AI the user set up in Home Assistant, or none:

- Without AI: a built-in checklist (runbook) per kind of problem.
- With AI: HomeCMDB writes a short brief (the problem, the device, what it
  hangs off, recent changes and earlier occurrences) and asks an AI Task
  entity (``ai_task.generate_data``) or a conversation agent
  (``conversation.process``). Read only: the AI gets text, no tools, and
  nothing is changed. Only on request, per problem, because the brief
  (names, addresses, models) goes to whatever service that AI uses.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

if TYPE_CHECKING:
    from .inventory import InventoryManager

_LOGGER = logging.getLogger(__name__)

# The built-in Home Assistant agent understands commands, not questions.
_SKIP_AGENTS = frozenset({"conversation.home_assistant"})
# Conversation agents that are not language models: they only take short
# voice-style commands and reject a problem description ("text_query too long").
_SKIP_PLATFORMS = frozenset({"google_assistant_sdk"})
MAX_BRIEF = 6000  # characters

RUNBOOKS: dict[str, dict[str, list[str]]] = {
    "offline": {
        "en": [
            "Is the device powered (plug, battery, fuse) and was anything moved?",
            "Does the router or access point it hangs off work, and do other devices there?",
            "Sleepy or battery device? It may only report every few hours: check the last report time.",
            "Did its IP address change (see changes)? A DHCP reservation helps.",
            "Restart the device; if it keeps happening, check the signal (wifi or Zigbee link quality).",
        ],
        "nl": [
            "Heeft het apparaat stroom (stekker, batterij, zekering) en is er iets verplaatst?",
            "Werkt de router of het access point waar het aan hangt, en de andere apparaten daar?",
            "Slapend of batterijapparaat? Het meldt zich misschien maar eens in de paar uur: kijk naar de laatste melding.",
            "Is het IP-adres veranderd (zie wijzigingen)? Een DHCP-reservering helpt.",
            "Herstart het apparaat; gebeurt het vaker, kijk dan naar het signaal (wifi of Zigbee-verbindingskwaliteit).",
        ],
    },
    "ip_conflict": {
        "en": [
            "Is it one device seen twice (same host name, private MAC)? Then merge the items.",
            "Has one of them a fixed IP inside the DHCP range? Move it out, or make a reservation.",
            "Check the DHCP leases in the router for both MAC addresses.",
        ],
        "nl": [
            "Is het één apparaat dat dubbel wordt gezien (zelfde hostnaam, privé-MAC)? Voeg de items dan samen.",
            "Heeft een van beide een vast IP binnen de DHCP-reeks? Zet het erbuiten, of maak een reservering.",
            "Bekijk de DHCP-leases in de router voor beide MAC-adressen.",
        ],
    },
    "ip_reused": {
        "en": [
            "Look up the address in the DHCP leases and reservations of the router: which MAC address should have it?",
            "Has the device that uses it now a fixed IP inside the DHCP range? Move it out, or make a reservation.",
            "Remove an old reservation or lease of a device that no longer uses the address.",
        ],
        "nl": [
            "Zoek het adres op bij de DHCP-leases en reserveringen van de router: welk MAC-adres hoort het te hebben?",
            "Heeft het apparaat dat het nu gebruikt een vast IP binnen de DHCP-reeks? Zet het erbuiten, of maak een reservering.",
            "Verwijder een oude reservering of lease van een apparaat dat het adres niet meer gebruikt.",
        ],
    },
    "update_available": {
        "en": [
            "Read the release notes for breaking changes.",
            "Make a backup first, then update outside busy hours.",
        ],
        "nl": [
            "Lees de release-opmerkingen op wijzigingen die iets breken.",
            "Maak eerst een back-up en update buiten drukke uren.",
        ],
    },
    "vulnerability": {
        "en": [
            "Check whether a firmware update fixes the CVEs (vendor site, release notes).",
            "Known exploited (KEV)? Update now, or take it off the internet / a guest or IoT network.",
            "Check that the CPE (product) is right; correct it in the CVE section if not.",
        ],
        "nl": [
            "Kijk of een firmware-update de CVE's oplost (site van de fabrikant, release-opmerkingen).",
            "Actief misbruikt (KEV)? Nu updaten, of haal het van internet / zet het op een gast- of IoT-netwerk.",
            "Controleer of de CPE (het product) klopt; pas hem anders aan bij CVE.",
        ],
    },
    "battery_low": {
        "en": ["Replace or charge the battery (see the battery type, if known)."],
        "nl": [
            "Vervang of laad de batterij (zie het batterijtype, als dat bekend is)."
        ],
    },
    "certificate_expiring": {
        "en": [
            "Renew the certificate on the device (often in its web interface or via ACME/Let's Encrypt).",
            "Self-signed? Renew it there, or ignore the problem if you accept that.",
        ],
        "nl": [
            "Vernieuw het certificaat op het apparaat (vaak in de webinterface of via ACME/Let's Encrypt).",
            "Zelf ondertekend? Vernieuw het daar, of negeer het probleem als je dat accepteert.",
        ],
    },
    "connection_failed": {
        "en": [
            "Is the device reachable on that address? Did the address change?",
            "Is the password or token still valid, and does it have the rights it needs?",
        ],
        "nl": [
            "Is het apparaat op dat adres bereikbaar? Is het adres veranderd?",
            "Klopt het wachtwoord of token nog, en heeft het de rechten die nodig zijn?",
        ],
    },
}


def runbook(rule: str, language: str) -> list[str]:
    """Checklist for a kind of problem in the user's language (en fallback)."""
    texts = RUNBOOKS.get(rule, {})
    return texts.get("nl" if language.startswith("nl") else "en") or texts.get("en", [])


def ai_agents(hass: HomeAssistant) -> list[dict[str, str]]:
    """AI Task entities first, then conversation agents (not the built-in)."""
    agents: list[dict[str, str]] = []
    registry = er.async_get(hass)
    for domain in ("ai_task", "conversation"):
        for state in hass.states.async_all(domain):
            if state.entity_id in _SKIP_AGENTS:
                continue
            entry = registry.async_get(state.entity_id)
            if entry is not None and entry.platform in _SKIP_PLATFORMS:
                continue
            agents.append(
                {
                    "entity_id": state.entity_id,
                    "name": state.name,
                    "kind": domain,
                }
            )
    return agents


def build_brief(manager: InventoryManager, key: str, language: str) -> str:
    """What the AI is told: problem, device, surroundings, changes, history."""
    problems = manager.problems
    problem = problems.problems.get(key)
    if problem is None:
        raise ValueError(f"Unknown problem {key}")
    cis = manager.cis
    lines = [
        (
            f"Problem: {problem.rule} (severity {problem.severity}, priority "
            f"{problem.priority}) since {problem.since}"
        ),
        f"Details: {_short(problem.details)}",
    ]
    for ci_id in problem.ci_ids:
        ci = cis.get(ci_id)
        if ci is None:
            continue
        fields = {
            "name": ci.name,
            "class": ci.ci_class,
            "manufacturer": ci.manufacturer,
            "model": ci.model,
            "firmware": ci.firmware,
            "integrations": ", ".join(ci.integrations),
            "ip": ", ".join(ci.ip_addresses[:3]),
            "hostname": ci.hostname,
            "transport": ci.transport,
            "connection": ci.connection_type,
            "wifi band": ci.wifi_band,
            "online": ci.online,
            "run state": ci.run_state,
            "last seen": ci.last_seen,
            "zigbee role": ci.mesh_role,
            "zigbee link quality": ci.mesh_lqi,
            "notes": ci.notes,
        }
        lines.append(
            "Device: "
            + "; ".join(f"{k}: {v}" for k, v in fields.items() if v not in (None, ""))
        )
        ups = [
            f"{r.type} {cis[r.to_ci].name}"
            for r in manager.relationships
            if r.from_ci == ci_id and r.to_ci in cis
        ]
        if ci.access_point and ci.access_point in cis:
            ups.append(f"access point {cis[ci.access_point].name}")
        if ci.mesh_parent and ci.mesh_parent in cis:
            ups.append(f"zigbee parent {cis[ci.mesh_parent].name}")
        if ups:
            lines.append("Depends on: " + ", ".join(dict.fromkeys(ups)))
        changes = manager.changes.as_list(ci_id, limit=10)
        if changes:
            lines.append(
                "Recent changes: "
                + "; ".join(
                    f"{c['ts'][:16]} {c['field']}: {c['old']} -> {c['new']}"
                    for c in changes
                )
            )
        history = problems.history.as_list(ci_id, limit=10)
        if history:
            lines.append(
                "Earlier problems: "
                + "; ".join(
                    f"{h['rule']} {h['opened'][:16]}-{(h.get('closed') or 'open')[:16]}"
                    for h in history
                )
            )
    checks = runbook(problem.rule, "en")
    if checks:
        lines.append("Usual checks: " + " ".join(checks))
    answer_in = "Dutch" if language.startswith("nl") else "English"
    brief = "\n".join(lines)[:MAX_BRIEF]
    return (
        "You help someone manage the devices in their home network with "
        "Home Assistant. Investigate this problem from the information below. "
        "Give the most likely causes, then concrete steps to check or fix it, "
        "most likely first. Be brief and practical; say what is uncertain. "
        f"Answer in {answer_in}.\n\n{brief}"
    )


async def async_investigate(
    hass: HomeAssistant, manager: InventoryManager, key: str, agent: str | None
) -> dict[str, Any]:
    """Checklist, and the AI's answer when an agent is given."""
    problem = manager.problems.problems.get(key)
    if problem is None:
        raise ValueError(f"Unknown problem {key}")
    language = hass.config.language or "en"
    brief = build_brief(manager, key, language)
    # The brief is also offered to copy into an AI app of your choice.
    result: dict[str, Any] = {
        "runbook": runbook(problem.rule, language),
        "brief": brief,
    }
    if not agent:
        return result
    if agent not in {a["entity_id"] for a in ai_agents(hass)}:
        raise ValueError(f"Unknown AI {agent}")
    tried: list[str] = []
    answer: Any = None
    for candidate in [agent, *_siblings(hass, agent)]:
        try:
            answer = await _ask(hass, candidate, brief, language)
        except Exception as err:  # noqa: BLE001 - any AI library error
            _LOGGER.warning("HomeCMDB: %s could not investigate: %r", candidate, err)
            tried.append(f"{candidate}: {_error_text(err)}")
            continue
        agent = candidate
        break
    else:
        raise ValueError("The AI did not answer. " + " | ".join(tried))
    result["answer"] = str(answer or "").strip()
    result["agent"] = agent
    return result


async def _ask(hass: HomeAssistant, agent: str, brief: str, language: str) -> Any:
    """One question to an AI Task entity or a conversation agent."""
    if agent.startswith("ai_task."):
        response = await hass.services.async_call(
            "ai_task",
            "generate_data",
            {
                "entity_id": agent,
                "task_name": "HomeCMDB problem investigation",
                "instructions": brief,
            },
            blocking=True,
            return_response=True,
        )
        data = (response or {}).get("data")
        return data if isinstance(data, str) else (str(data) if data else None)
    response = await hass.services.async_call(
        "conversation",
        "process",
        {"agent_id": agent, "text": brief, "language": language},
        blocking=True,
        return_response=True,
    )
    reply = (response or {}).get("response") or {}
    if reply.get("response_type") == "error":
        code = (reply.get("data") or {}).get("code") or "error"
        speech = reply.get("speech", {}).get("plain", {}).get("speech") or ""
        raise HomeAssistantError(f"{code}: {speech}".strip(": "))
    return reply.get("speech", {}).get("plain", {}).get("speech")


def _siblings(hass: HomeAssistant, agent: str) -> list[str]:
    """Other agents of the same integration entry (fallback when one fails).

    An AI integration often offers both an AI Task entity and a
    conversation agent; when one refuses, the other may still answer.
    """
    registry = er.async_get(hass)
    entry = registry.async_get(agent)
    if entry is None or entry.config_entry_id is None:
        return []
    known = {a["entity_id"] for a in ai_agents(hass)}
    return [
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.config_entry_id)
        if e.entity_id != agent and e.entity_id in known
    ]


def _error_text(err: Exception) -> str:
    """A readable error, also when the library gives no message."""
    text = str(err).strip()
    name = type(err).__name__
    return f"{name}: {text}" if text and name not in text else text or name


def _short(details: dict[str, Any]) -> str:
    parts = []
    for key, value in details.items():
        if key in ("cves",) and isinstance(value, list):
            value = ", ".join(
                f"{c.get('id')} (CVSS {c.get('cvss')}{', KEV' if c.get('kev') else ''})"
                for c in value[:5]
            )
        parts.append(f"{key}: {value}")
    return "; ".join(parts)[:1500]
