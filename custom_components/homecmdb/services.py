"""Service mapping: what a business service needs, all the way down.

A business service (class ``business_service``, e.g. "Photos" or "Internet")
is an item the user adds by hand and links with ``depends_on`` to the
applications or devices it uses. Everything below follows from relations
HomeCMDB already knows: the container runs on a Docker engine, that runs on
a VM, on a hypervisor, on a host with disks and network cards, connected to
a switch and the router. Generic: only relation types are used, no names.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .const import (
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_OPERATING_SYSTEM,
    CLASS_SERVICE,
    REL_CONNECTED_TO,
    REL_DEPENDS_ON,
    REL_PART_OF,
    REL_PASSTHROUGH,
    REL_RUNS_ON,
)
from .models import ConfigurationItem

#: Follow these relations from the item to what it needs.
OUTGOING = frozenset({REL_DEPENDS_ON, REL_RUNS_ON, REL_CONNECTED_TO})
#: Follow these backwards: a host needs its disks and network cards (part of
#: it), a VM needs the card passed through to it, a Compose project needs
#: its containers.
INCOMING = frozenset({REL_PART_OF, REL_PASSTHROUGH})
MAX_DEPTH = 25
#: Software without a status of its own: it works when what it needs works.
DERIVED_STATUS_CLASSES = frozenset(
    {CLASS_BUSINESS_SERVICE, CLASS_SERVICE, CLASS_APPLICATION, CLASS_OPERATING_SYSTEM}
)
#: What such an item needs directly.
NEEDS = frozenset({REL_DEPENDS_ON, REL_RUNS_ON})
SOURCE_DERIVED = "dependencies"


def is_service(ci: ConfigurationItem, depends: set[str]) -> bool:
    """A business service, or any service the user made depend on something.

    ``depends``: CI ids with an outgoing "depends on" relation.
    """
    return ci.ci_class == CLASS_BUSINESS_SERVICE or (
        ci.ci_class == CLASS_SERVICE and ci.ci_id in depends
    )


def service_closure(service_id: str, relationships: Iterable[Any]) -> list[str]:
    """CI ids a service depends on, nearest first (the service excluded)."""
    out: dict[str, list[str]] = {}
    back: dict[str, list[str]] = {}
    for rel in relationships:
        if rel.type in OUTGOING:
            out.setdefault(rel.from_ci, []).append(rel.to_ci)
        if rel.type in INCOMING:
            back.setdefault(rel.to_ci, []).append(rel.from_ci)
    seen = {service_id}
    order: list[str] = []
    level = [service_id]
    for _ in range(MAX_DEPTH):
        nxt: list[str] = []
        for ci_id in level:
            for other in (*out.get(ci_id, ()), *back.get(ci_id, ())):
                if other not in seen:
                    seen.add(other)
                    order.append(other)
                    nxt.append(other)
        if not nxt:
            break
        level = nxt
    return order


def map_services(
    cis: dict[str, ConfigurationItem], relationships: list[Any]
) -> dict[str, list[str]]:
    """Fill service_members / used_by_services; return service -> members."""
    for ci in cis.values():
        ci.service_members = []
        ci.used_by_services = []
    result: dict[str, list[str]] = {}
    depends = {r.from_ci for r in relationships if r.type == REL_DEPENDS_ON}
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        if not is_service(ci, depends):
            continue
        members = [m for m in service_closure(ci.ci_id, relationships) if m in cis]
        ci.service_members = members
        result[ci.ci_id] = members
        for member in members:
            cis[member].used_by_services.append(ci.ci_id)
    return result


def derive_status(
    cis: dict[str, ConfigurationItem], relationships: Iterable[Any]
) -> None:
    """Give software without a status of its own the status of what it needs.

    Down when something it needs is down; up when what it needs is up (items
    without any status, such as a share, follow their own needs in turn).
    """
    needs: dict[str, list[str]] = {}
    for rel in relationships:
        if rel.type in NEEDS and rel.to_ci in cis and rel.from_ci != rel.to_ci:
            needs.setdefault(rel.from_ci, []).append(rel.to_ci)
    derived: dict[str, bool | None] = {}

    def status(ci_id: str, path: frozenset[str]) -> bool | None:
        ci = cis[ci_id]
        if ci.online is not None and ci.sources.get("online") != SOURCE_DERIVED:
            return ci.online
        if ci_id in derived:
            return derived[ci_id]
        if ci.ci_class not in DERIVED_STATUS_CLASSES or ci_id in path:
            return None
        if len(path) > MAX_DEPTH:
            return None
        found = [status(o, path | {ci_id}) for o in needs.get(ci_id, ())]
        value = False if False in found else True if True in found else None
        derived[ci_id] = value
        return value

    for ci in cis.values():
        if ci.ci_class not in DERIVED_STATUS_CLASSES or ci.ci_id not in needs:
            continue
        if ci.online is not None and ci.sources.get("online") != SOURCE_DERIVED:
            continue
        value = status(ci.ci_id, frozenset())
        ci.online = value
        if value is None:
            ci.sources.pop("online", None)
        else:
            ci.sources["online"] = SOURCE_DERIVED
