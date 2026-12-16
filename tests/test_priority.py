"""Priorities of problems and suggestions: most important first."""

from custom_components.homecmdb.models import ConfigurationItem, Relationship
from custom_components.homecmdb.problems import (
    Problem,
    count_dependents,
    prioritise,
    priority_level,
)


def _ci(ci_id: str, ci_class: str = "iot_device") -> ConfigurationItem:
    return ConfigurationItem(
        ci_id=ci_id, name=ci_id, ci_class=ci_class, first_seen="2026-01-01"
    )


def _p(rule: str, severity: str, ci_id: str, **details) -> Problem:
    return Problem(
        key=f"{rule}:{ci_id}",
        rule=rule,
        severity=severity,
        ci_ids=[ci_id],
        since="2026-01-01",
        details=details,
    )


def test_priorities() -> None:
    """Severity first, then the kind of problem and the impact."""
    cis = {c.ci_id: c for c in (_ci("switch", "network_device"), _ci("plug"))}
    rels = [Relationship(f"dev{i}", "switch", "connected_to", "x") for i in range(6)]
    deps = count_dependents(rels)
    prio = lambda p: prioritise(p, cis, deps)

    switch_offline = prio(_p("offline", "warning", "switch"))
    plug_offline = prio(_p("offline", "warning", "plug"))
    warranty = prio(_p("warranty_expiring", "warning", "plug"))
    kev = prio(_p("vulnerability", "error", "plug", cves=[{"kev": True}]))
    cve = prio(_p("vulnerability", "error", "plug", cves=[{"kev": False}]))
    conflict_one_device = prio(
        _p("ip_conflict", "warning", "plug", same_device=["random_mac"])
    )
    discovered = prio(_p("connect_suggestion", "info", "switch", source="discovered"))
    supported = prio(_p("connect_suggestion", "info", "switch", source="dhcp"))

    assert kev > cve > plug_offline > warranty
    assert kev > switch_offline > plug_offline  # 6 devices hang off the switch
    assert plug_offline > conflict_one_device
    assert discovered > supported  # impact does not count for advice
    assert supported < plug_offline
    assert priority_level(kev) == "high"
    assert priority_level(switch_offline) == "high"
    assert priority_level(plug_offline) == "medium"
    assert priority_level(supported) == "low"
    assert all(1 <= p <= 99 for p in (kev, discovered, supported))
