"""Connection suggestions: devices where logging in would tell more.

Generic signatures (words in name, hostname, model or manufacturer, and the
integrations of a CI) point at a kind of system. For each, HomeCMDB knows
what logging in adds and how: one of its own connections (Proxmox VE, a
switch), the router adapter, or a Home Assistant integration. A suggestion
disappears once that is set up, and can be ignored like a problem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant

from .models import ConfigurationItem

HOW_CONNECTION = "connection"  # HomeCMDB: Configure > Connections
HOW_ROUTER = "router"  # HomeCMDB: Configure > Router
HOW_INTEGRATION = "integration"  # a Home Assistant integration


@dataclass(frozen=True, slots=True)
class Signature:
    """A kind of system where logging in gives more information."""

    target: str  # key for texts in the panel
    how: str
    pattern: re.Pattern[str]
    adapter: str | None = None  # HomeCMDB connection or router adapter
    integration: str | None = None  # HA integration domain
    integrations: tuple[str, ...] = ()  # CIs of these integrations match too
    # One suggestion for the whole system (a cluster), not per CI.
    per_system: bool = False


def _p(words: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])", re.IGNORECASE)


SIGNATURES: tuple[Signature, ...] = (
    Signature(
        "proxmox",
        HOW_CONNECTION,
        _p(r"proxmox|pve\d*"),
        adapter="proxmox",
        integrations=("proxmoxve",),
        per_system=True,
    ),
    Signature(
        "tplink_easy_smart",
        HOW_CONNECTION,
        # TL-SG105E, TL-SG108E, TL-SG116E, TL-SG1016DE, TL-SG108PE, ...
        _p(r"(?:tl-?)?sg1\d{2,3}(?:m?p?e|de)"),
        adapter="tplink_easy_smart",
    ),
    Signature(
        "opnsense",
        HOW_ROUTER,
        _p(r"opnsense"),
        adapter="opnsense",
        integrations=("opnsense",),
        per_system=True,
    ),
    Signature(
        "pi_hole",
        HOW_CONNECTION,
        _p(r"pi-?hole"),
        adapter="pihole",
        integrations=("pi_hole",),
        per_system=True,
    ),
    Signature(
        "synology",
        HOW_INTEGRATION,
        _p(r"synology|diskstation|ds\d{3,4}\+?"),
        integration="synology_dsm",
    ),
    Signature(
        "openmediavault",
        HOW_INTEGRATION,
        _p(r"openmediavault|omv"),
        integration="openmediavault",
    ),
    Signature(
        "unifi",
        HOW_INTEGRATION,
        _p(r"unifi|ubiquiti|udm(?:-?pro)?|usg"),
        integration="unifi",
    ),
    Signature(
        "fritzbox", HOW_INTEGRATION, _p(r"fritz!?\s?box|avm"), integration="fritz"
    ),
    Signature(
        "printer",
        HOW_INTEGRATION,
        _p(r"printer|laserjet|officejet|deskjet|pixma|ecotank|mfc-\w+|hl-\w+"),
        integration="ipp",
    ),
    Signature(
        "alarm_panel",
        HOW_INTEGRATION,
        _p(
            r"ge security|interlogix|alarm(?:panel)?|ajax systems|visonic|risco"
            r"|paradox|texecom|pyronix|jablotron"
        ),
    ),
)


def find_suggestions(
    hass: HomeAssistant,
    cis: dict[str, ConfigurationItem],
    *,
    router_adapter: str | None,
    connections: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Suggestions as dicts: target, how, adapter, integration, ci_ids."""
    configured = {entry.domain for entry in hass.config_entries.async_entries()}
    adapters = {c.get("adapter") for c in connections}
    hosts = {_host(c.get("url")) for c in connections if c.get("url")}
    found: dict[str, dict[str, Any]] = {}
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        if ci.disabled or ci.stale or ci.connection:
            continue
        text = " ".join(filter(None, (ci.name, ci.hostname, ci.model, ci.manufacturer)))
        for sig in SIGNATURES:
            if not (
                sig.pattern.search(text)
                or any(i in ci.integrations for i in sig.integrations)
            ):
                continue
            if sig.how == HOW_ROUTER and router_adapter:
                break
            if sig.how == HOW_CONNECTION and (
                (sig.per_system and sig.adapter in adapters)
                or hosts & {*ci.ip_addresses, (ci.hostname or "").lower()}
            ):
                break
            # Integrations: only for what Home Assistant does not know yet.
            if sig.how == HOW_INTEGRATION and (
                ci.present_in_ha or (sig.integration or "") in configured
            ):
                break
            key = sig.target if sig.per_system else f"{sig.target}:{ci.ci_id}"
            item = found.setdefault(
                key,
                {
                    "key": key,
                    "target": sig.target,
                    "how": sig.how,
                    "adapter": sig.adapter,
                    "integration": sig.integration,
                    "ci_ids": [],
                },
            )
            item["ci_ids"].append(ci.ci_id)
            break  # one suggestion per CI: the first matching signature
    return list(found.values())


def _host(url: str | None) -> str:
    url = str(url or "").strip().lower()
    url = url.split("://", 1)[-1]
    return url.split("/", 1)[0].rsplit(":", 1)[0] if url.count(":") <= 1 else url
