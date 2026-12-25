"""One item per virtual machine: fold the VM into the system that runs in it.

Proxmox (and other hypervisors) report a guest as a virtual machine; the
router, an integration or a connection report the same machine as a network
device, a NAS or a firewall. HomeCMDB links them with "runs on", which on
the map and in the list looks like the machine is there twice.

When exactly one such *system* (not an application or a service) runs on a
VM, the VM is folded into that system: the system keeps its id (so the
router, connections and relations keep pointing at it), takes over the VM's
place on the hypervisor and its Home Assistant devices, and lists the VM
under "Merged from". Splitting it there keeps them apart again.

Generic: only classes and relations are used, never names.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from .const import (
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_CLIENT,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_OPERATING_SYSTEM,
    CLASS_SERVICE,
    CLASS_UNKNOWN,
    CLASS_VIRTUAL_MACHINE,
    REL_RUNS_ON,
    SOURCE_MANUAL,
)
from .models import ConfigurationItem, Member, Relationship
from .run_state import set_run_state

#: Classes that are software on a machine, never the machine itself.
NOT_A_SYSTEM = frozenset(
    {
        CLASS_APPLICATION,
        CLASS_SERVICE,
        CLASS_BUSINESS_SERVICE,
        CLASS_OPERATING_SYSTEM,
        CLASS_CONTAINER,
        CLASS_FILE_SYSTEM,
        CLASS_HYPERVISOR,
        CLASS_VIRTUAL_MACHINE,
    }
)
#: A system with one of these classes is really a virtual machine.
VAGUE_CLASSES = frozenset({CLASS_HARDWARE, CLASS_UNKNOWN, CLASS_CLIENT})
MATCH_VM = "virtual_machine"


def _rank(ci: ConfigurationItem, preferred: set[str]) -> tuple[int, ...]:
    """Which system keeps the id when more than one runs on the VM."""
    return (
        ci.ci_id in preferred,
        ci.connection is not None,
        ci.present_in_ha,
        any(i.kind == "mac" for i in ci.interfaces),
        ci.ci_id,  # stable when nothing else decides
    )


def fold_virtual_machines(
    cis: dict[str, ConfigurationItem],
    relationships: list[Relationship],
    *,
    is_vm: Callable[[ConfigurationItem], bool],
    kept_apart: Callable[[str, str], bool],
    preferred: Iterable[str] = (),
) -> tuple[list[Relationship], dict[str, list[str]]]:
    """Fold VMs into their system; return new relations and system -> VMs.

    ``kept_apart(a, b)`` tells whether the user split the two; ``preferred``
    are ids that should stay (e.g. the router).
    """
    preferred = set(preferred)
    on_vm: dict[str, list[ConfigurationItem]] = {}
    for rel in relationships:
        if rel.type != REL_RUNS_ON or rel.from_ci == rel.to_ci:
            continue
        vm, system = cis.get(rel.to_ci), cis.get(rel.from_ci)
        if vm is None or system is None or not is_vm(vm):
            continue
        if system.ci_class in NOT_A_SYSTEM or kept_apart(vm.ci_id, system.ci_id):
            continue
        on_vm.setdefault(vm.ci_id, []).append(system)

    into: dict[str, str] = {}  # VM id -> system id
    for vm_id, systems in on_vm.items():
        unique = {s.ci_id: s for s in systems}.values()
        best = max(unique, key=lambda s: _rank(s, preferred))
        if best.ci_id in into.values():
            continue  # one machine is one VM: a second match stays a relation
        into[vm_id] = best.ci_id
    if not into:
        return relationships, {}

    folded: dict[str, list[str]] = {}
    for vm_id, system_id in into.items():
        absorb(cis[system_id], cis.pop(vm_id))
        folded.setdefault(system_id, []).append(vm_id)

    return retarget(relationships, into), folded


def retarget(
    relationships: list[Relationship], into: dict[str, str]
) -> list[Relationship]:
    """Point the relations of folded items at the item they became part of.

    Drops relations between the two ("system runs on VM") and relations that
    now say the same thing twice.
    """
    existing = {
        (r.from_ci, r.type, r.to_ci)
        for r in relationships
        if r.from_ci not in into and r.to_ci not in into
    }
    result: list[Relationship] = []
    for rel in relationships:
        a, b = into.get(rel.from_ci, rel.from_ci), into.get(rel.to_ci, rel.to_ci)
        if a == b:
            continue
        if (a, b) != (rel.from_ci, rel.to_ci):
            if (a, rel.type, b) in existing:
                continue
            existing.add((a, rel.type, b))
        result.append(Relationship(a, b, rel.type, rel.source))
    return result


def absorb(
    system: ConfigurationItem, vm: ConfigurationItem, match: str = MATCH_VM
) -> None:
    """Give ``system`` what only the VM knows."""
    if not system.members:
        system.members.append(
            Member(
                record_id=system.ci_id,
                ha_device_id=system.ha_device_id,
                name=system.name,
                integrations=list(system.integrations),
                manufacturer=system.manufacturer,
                model=system.model,
            )
        )
    system.members.append(
        Member(
            record_id=vm.ci_id,
            ha_device_id=vm.ha_device_id,
            name=vm.name,
            integrations=list(vm.integrations),
            manufacturer=vm.manufacturer,
            model=vm.model,
            match=[match],
        )
    )
    system.members.extend(m for m in vm.members if m.record_id != vm.ci_id)
    if (
        match == MATCH_VM
        and system.ci_class in VAGUE_CLASSES
        and system.sources.get("ci_class") != SOURCE_MANUAL
    ):
        system.ci_class = CLASS_VIRTUAL_MACHINE
        system.sources["ci_class"] = vm.sources.get("ci_class", "proxmox")
        system.class_reason = None
    for device_id in vm.ha_device_ids or ([vm.ha_device_id] if vm.ha_device_id else []):
        if device_id not in system.ha_device_ids:
            system.ha_device_ids.append(device_id)
    if system.ha_device_id is None:
        system.ha_device_id = vm.ha_device_id
    system.present_in_ha = system.present_in_ha or vm.present_in_ha
    for domain in vm.integrations:
        if domain not in system.integrations:
            system.integrations.append(domain)
    for label in vm.labels:
        if label not in system.labels:
            system.labels.append(label)
    for ip in vm.ip_addresses:
        if ip not in system.ip_addresses:
            system.ip_addresses.append(ip)
    if system.online is None:
        system.online = vm.online
    if vm.run_state:
        set_run_state(system, vm.run_state)
    if vm.first_seen and (not system.first_seen or vm.first_seen < system.first_seen):
        system.first_seen = vm.first_seen
    for key in ("area", "floor", "connection", "hostname", "last_seen"):
        if getattr(system, key) is None and getattr(vm, key) is not None:
            setattr(system, key, getattr(vm, key))
    system.pending_updates.extend(
        u for u in vm.pending_updates if u not in system.pending_updates
    )
    if not system.storage and vm.storage:
        system.storage = vm.storage
