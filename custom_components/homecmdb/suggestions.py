"""Connection suggestions: devices where logging in would tell more.

Generic signatures (words in name, hostname, model or manufacturer, and the
integrations of a CI) point at a kind of system. For each, HomeCMDB knows
what logging in adds and how: one of its own connections (Proxmox VE, a
switch), the router adapter, or a Home Assistant integration. A suggestion
disappears once that is set up, and can be ignored like a problem.

Home Assistant itself also knows which devices an integration supports:
devices it discovered (zeroconf, SSDP, DHCP) but that were not added yet,
and the DHCP matchers (MAC prefix and host name) of every integration. A
network device that matches one, for an integration that is not set up,
gets an "ha_integration" suggestion.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import fnmatch
from typing import Any

from homeassistant.core import HomeAssistant, callback

from .const import TRACKER_INTEGRATIONS
from .models import ConfigurationItem

HOW_CONNECTION = "connection"  # HomeCMDB: Configure > Connections
HOW_ROUTER = "router"  # HomeCMDB: Configure > Router
HOW_INTEGRATION = "integration"  # a Home Assistant integration
TARGET_HA = "ha_integration"  # supported by an HA integration (see module doc)
# Discovery sources whose data names an address HomeCMDB can match.
DISCOVERY_SOURCES = ("dhcp", "zeroconf", "homekit", "ssdp")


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
        "pfsense",
        HOW_ROUTER,
        _p(r"pfsense"),
        adapter="pfsense",
        integrations=("pfsense",),
        per_system=True,
    ),
    Signature(
        "openwrt",
        HOW_ROUTER,
        _p(r"openwrt|lede"),
        adapter="openwrt",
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
        "adguard",
        HOW_CONNECTION,
        _p(r"adguard(?: ?home)?"),
        adapter="adguard",
        integrations=("adguard",),
        per_system=True,
    ),
    Signature(
        "technitium",
        HOW_CONNECTION,
        _p(r"technitium"),
        adapter="technitium",
        per_system=True,
    ),
    Signature(
        "portainer",
        HOW_CONNECTION,
        _p(r"portainer"),
        adapter="portainer",
        integrations=("portainer",),
        per_system=True,
    ),
    Signature(
        "unraid",
        HOW_CONNECTION,
        _p(r"unraid"),
        adapter="unraid",
        integrations=("unraid",),
        per_system=True,
    ),
    Signature(
        "truenas",
        HOW_CONNECTION,
        _p(r"truenas|freenas"),
        adapter="truenas",
        integrations=("truenas",),
        per_system=True,
    ),
    Signature(
        "qnap",
        HOW_CONNECTION,
        _p(r"qnap|quts"),
        adapter="qnap",
        integrations=("qnap",),
        per_system=True,
    ),
    Signature(
        "synology",
        HOW_CONNECTION,
        _p(r"synology|diskstation|ds\d{3,4}\+?"),
        adapter="synology",
        integrations=("synology_dsm",),
        per_system=True,
    ),
    Signature(
        "openmediavault",
        HOW_CONNECTION,
        _p(r"openmediavault|omv"),
        adapter="omv",
        integrations=("openmediavault",),
        per_system=True,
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
    discovered: Iterable[dict[str, Any]] = (),
    dhcp_matchers: Iterable[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Suggestions as dicts: target, how, adapter, integration, ci_ids.

    ``discovered``: see ``discovered_devices``; ``dhcp_matchers``: from
    ``homeassistant.loader.async_get_dhcp``.
    """
    configured = {entry.domain for entry in hass.config_entries.async_entries()}
    adapters = {c.get("adapter") for c in connections}
    hosts = {_host(c.get("url")) for c in connections if c.get("url")}
    found: dict[str, dict[str, Any]] = {}
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        if ci.disabled or ci.stale or ci.connection:
            continue
        text = " ".join(filter(
                None,
                (ci.name, ci.original_name, ci.hostname, ci.model, ci.manufacturer),
            ))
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
    taken = {c for item in found.values() for c in item["ci_ids"]}
    for item in ha_integration_suggestions(
        cis, configured, discovered, dhcp_matchers, taken
    ):
        found[item["key"]] = item
    return list(found.values())


def ha_integration_suggestions(
    cis: dict[str, ConfigurationItem],
    configured: set[str],
    discovered: Iterable[dict[str, Any]],
    dhcp_matchers: Iterable[dict[str, Any]],
    taken: set[str],
) -> list[dict[str, Any]]:
    """Network devices that a Home Assistant integration supports.

    A device HA discovered and offers to add comes first (strongest
    evidence); otherwise a DHCP matcher of an integration that is not set
    up. Never for the integration a CI already comes from.
    """
    by_ip: dict[str, list[ConfigurationItem]] = {}
    by_mac: dict[str, list[ConfigurationItem]] = {}
    by_host: dict[str, list[ConfigurationItem]] = {}
    candidates: list[ConfigurationItem] = []
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        if ci.disabled or ci.stale or ci.ci_id in taken:
            continue
        macs = [_mac(i.address) for i in ci.interfaces if i.kind == "mac"]
        macs = [m for m in macs if m]
        if not (macs or ci.ip_addresses):
            continue  # not a network device
        candidates.append(ci)
        for ip in ci.ip_addresses:
            by_ip.setdefault(ip, []).append(ci)
        for mac in macs:
            by_mac.setdefault(mac, []).append(ci)
        if ci.hostname:
            by_host.setdefault(_hostname(ci.hostname), []).append(ci)

    found: dict[str, dict[str, Any]] = {}

    def add(ci: ConfigurationItem, domain: str, source: str) -> None:
        if domain in ci.integrations or ci.ci_id in taken:
            return
        taken.add(ci.ci_id)
        key = f"{TARGET_HA}:{domain}:{ci.ci_id}"
        found[key] = {
            "key": key,
            "target": TARGET_HA,
            "how": HOW_INTEGRATION,
            "adapter": None,
            "integration": domain,
            "source": source,
            "ci_ids": [ci.ci_id],
        }

    for flow in discovered:
        domain = flow.get("domain")
        if not domain:
            continue
        matches: list[ConfigurationItem] = []
        if mac := _mac(flow.get("mac") or ""):
            matches = by_mac.get(mac, [])
        if not matches and flow.get("ip"):
            matches = by_ip.get(flow["ip"], [])
        if not matches and flow.get("hostname"):
            matches = by_host.get(_hostname(flow["hostname"]), [])
        if len(matches) == 1:  # an IP shared by two CIs is no proof
            add(matches[0], domain, "discovered")

    matchers = [
        m
        for m in dhcp_matchers
        if m.get("domain")
        and m["domain"] not in configured
        and (m.get("macaddress") or m.get("hostname"))
        and not m.get("registered_devices")
    ]
    if not matchers:
        return list(found.values())
    for ci in candidates:
        # Already in Home Assistant through a real integration? A router or
        # presence integration alone does not count.
        if ci.ci_id in taken or (ci.present_in_ha and not _only_trackers(ci)):
            continue
        macs = {
            m.replace(":", "").upper()
            for i in ci.interfaces
            if i.kind == "mac" and (m := _mac(i.address))
        }
        host = _hostname(ci.hostname or "")
        for matcher in matchers:
            if matcher.get("hostname") and not (
                host and fnmatch(host, matcher["hostname"].lower())
            ):
                continue
            if matcher.get("macaddress") and not any(
                fnmatch(mac, matcher["macaddress"].upper()) for mac in macs
            ):
                continue
            add(ci, matcher["domain"], "dhcp")
            break
    return list(found.values())


def _only_trackers(ci: ConfigurationItem) -> bool:
    return all(i in TRACKER_INTEGRATIONS for i in ci.integrations)


@callback
def discovered_devices(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Devices Home Assistant discovered and offers to add (not ignored).

    Uses the public flow-manager lookup by discovery-data type; the data is
    collected by the matcher, in the same order as the flows it returns.
    """
    found: list[dict[str, Any]] = []
    manager = hass.config_entries.flow
    for info_type in _service_info_types():
        data: list[Any] = []

        def collect(info: Any, data: list[Any] = data) -> bool:
            data.append(info)
            return True

        flows = manager.async_progress_by_init_data_type(info_type, collect)
        for flow, info in zip(flows, data, strict=False):
            if flow.get("context", {}).get("source") not in DISCOVERY_SOURCES:
                continue
            found.append({"domain": flow.get("handler"), **_address_of(info)})
    return found


def _service_info_types() -> list[type]:
    types: list[type] = []
    try:
        from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

        types.append(DhcpServiceInfo)
    except ImportError:  # pragma: no cover
        pass
    try:
        from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

        types.append(ZeroconfServiceInfo)
    except ImportError:  # pragma: no cover
        pass
    try:
        from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

        types.append(SsdpServiceInfo)
    except ImportError:  # pragma: no cover
        pass
    return types


def _address_of(info: Any) -> dict[str, str]:
    """IP, MAC and host name from DHCP/zeroconf/SSDP discovery data."""
    ip = getattr(info, "ip", None) or getattr(info, "host", None)
    if not ip and (location := getattr(info, "ssdp_location", None)):
        ip = _host(location)
    return {
        "ip": str(ip or ""),
        "mac": str(getattr(info, "macaddress", "") or ""),
        "hostname": str(getattr(info, "hostname", "") or ""),
    }


def _mac(value: str) -> str | None:
    digits = re.sub(r"[^0-9a-f]", "", str(value).lower())
    if len(digits) != 12:
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def _hostname(value: str) -> str:
    """Host name without domain (".local.", ".lan") in lower case."""
    return value.strip().lower().rstrip(".").split(".", 1)[0]


def _host(url: str | None) -> str:
    url = str(url or "").strip().lower()
    url = url.split("://", 1)[-1]
    return url.split("/", 1)[0].rsplit(":", 1)[0] if url.count(":") <= 1 else url
