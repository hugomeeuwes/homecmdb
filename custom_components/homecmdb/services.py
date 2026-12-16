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
    CLASS_BUSINESS_SERVICE,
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
    for ci in sorted(cis.values(), key=lambda c: c.name.lower()):
        if ci.ci_class != CLASS_BUSINESS_SERVICE:
            continue
        members = [m for m in service_closure(ci.ci_id, relationships) if m in cis]
        ci.service_members = members
        result[ci.ci_id] = members
        for member in members:
            cis[member].used_by_services.append(ci.ci_id)
    return result
