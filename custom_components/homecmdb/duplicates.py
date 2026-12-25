"""Merge suggestions that need more than one device's own data.

reconcile.py compares what Home Assistant's registries say about devices.
Here the finished items are compared, after the network and the connections
were merged in:

* ``host_address``: an integration was set up with an address that another
  item now has on the network (Local Tuya, ping, an alarm panel, ...);
* ``same_container``: a container or Compose project has the same name on the
  same machine in an integration and in a HomeCMDB connection;
* ``same_disk``: the same for a disk, by serial number or device name;
* ``same_vm``: two systems (not programs) were both found to be the one that
  runs in the same virtual machine;
* ``same_name``: a network client carries the name that a device in Home
  Assistant ended up with (reconcile.py compares the names of the sources).

These are suggestions only: nothing is merged before the user agrees. Every
lookup goes through an index, so the work grows with the number of items and
not with the number of pairs.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import Any

from .apphost import HOST_KEYS, NOT_A_HOST, host_of, is_ip, is_local, short_name
from .const import (
    CLASS_APPLICATION,
    CLASS_CLIENT,
    CLASS_CONTAINER,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_NETWORK_DEVICE,
    CLASS_OPERATING_SYSTEM,
    CLASS_UNKNOWN,
    CLASS_VIRTUAL_MACHINE,
    REL_CONNECTED_TO,
    REL_PART_OF,
    REL_RUNS_ON,
    SOURCE_MANUAL,
)
from .guess import host_key
from .models import ConfigurationItem, Relationship, Suggestion
from .proxmox import url_host

REASON_ADDRESS = "host_address"
REASON_VM_ADDRESS = "vm_address"
REASON_CONTAINER = "same_container"
REASON_DISK = "same_disk"
REASON_SAME_VM = "same_vm"
REASON_NAME = "same_name"

KIND_CONTAINER = "container"
KIND_STACK = "stack"
_KIND_WORDS = {
    "container": KIND_CONTAINER,
    "docker": KIND_CONTAINER,
    "compose": KIND_STACK,
    "stack": KIND_STACK,
    "project": KIND_STACK,
}
# Items an integration's address does not identify: software on a machine.
_NOT_A_DEVICE = NOT_A_HOST | {
    CLASS_CONTAINER,
    CLASS_HYPERVISOR,
    CLASS_OPERATING_SYSTEM,
    CLASS_VIRTUAL_MACHINE,
}
# What the system in a virtual machine is seen as.
_SYSTEM_CLASSES = {
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_NETWORK_DEVICE,
    CLASS_UNKNOWN,
}
_MIN_SERIAL = 6
_MIN_NAME = 6
_MAX_DEPTH = 8


def configured_hosts(
    settings: Iterable[dict[str, Any]], identifiers: Iterable[str], only_device: bool
) -> set[str]:
    """Local addresses at which an integration reaches one device.

    ``settings`` are the data and the options of its config entry. An entry
    for one device has the address at the top; an entry for several devices
    has a table of settings per device id. ``only_device``: the entry has no
    other devices, so the address at the top is this device's.
    """
    ids = [i.lower() for i in identifiers]
    found: set[str] = set()
    for data in settings:
        tables = [v for v in data.values() if isinstance(v, dict)]
        rows = [
            row
            for table in tables
            for key, row in table.items()
            if isinstance(row, dict)
            and len(str(key)) >= _MIN_SERIAL
            and any(str(key).lower() in i for i in ids)
        ]
        if only_device:
            rows.append(data)
        for row in rows:
            for key in HOST_KEYS:
                if (host := host_of(row.get(key))) and is_local(host):
                    found.add(host)
                    break
    return found


def address_suggestions(
    cis: dict[str, ConfigurationItem],
    relationships: list[Relationship],
    hosts: dict[str, set[str]],
    skip: set[str],
) -> list[Suggestion]:
    """Items set up with an address that one other item now has.

    ``hosts``: item id -> addresses from the integration's settings.
    ``skip``: items that are never the other one (the HA machine).
    """
    if not hosts:
        return []
    at: dict[str, list[str]] = defaultdict(list)
    for ci in cis.values():
        if (
            ci.ci_id in skip
            or ci.upstream
            or ci.disabled
            or ci.online is False
            or ci.ci_class in NOT_A_HOST | {CLASS_CONTAINER}
            or not any(i.kind == "mac" for i in ci.interfaces)
        ):
            continue
        for ip in ci.ip_addresses:
            at[ip].append(ci.ci_id)
        if ci.hostname:
            at[short_name(ci.hostname)].append(ci.ci_id)
    related = {
        frozenset((r.from_ci, r.to_ci)) for r in relationships if r.type == REL_RUNS_ON
    }
    result: list[Suggestion] = []
    for ci_id, addresses in hosts.items():
        ci = cis.get(ci_id)
        if ci is None or ci.ci_class in _NOT_A_DEVICE:
            continue
        for address in sorted(addresses):
            found = set(at.get(address if is_ip(address) else short_name(address), ()))
            if len(found) != 1:
                continue  # nobody, or not clear who
            other = cis[found.pop()]
            if (
                other.ci_id == ci_id
                or frozenset((ci_id, other.ci_id)) in related
                or set(ci.integrations) & set(other.integrations)
            ):
                continue
            result.append(Suggestion(ci_id, other.ci_id, REASON_ADDRESS))
    return result


def name_suggestions(cis: dict[str, ConfigurationItem]) -> list[Suggestion]:
    """Network clients named like one device of Home Assistant.

    One phone can be several clients: it has another (private) MAC address on
    each wifi network, and the app in Home Assistant knows none of them. So
    every client with the name is suggested, but only for a specific name
    ("iPhone" is not) that no second device in Home Assistant has.
    """
    devices: dict[str, list[str]] = defaultdict(list)
    clients: dict[str, list[str]] = defaultdict(list)
    for ci in cis.values():
        if ci.disabled or ci.stale or ci.upstream or ci.manual:
            continue
        in_ha = bool(ci.ha_device_id)
        if in_ha and (not ci.present_in_ha or ci.ci_class in _NOT_A_DEVICE):
            continue
        if not in_ha and not any(i.kind == "mac" for i in ci.interfaces):
            continue
        for name in {
            _norm(host_key(n)) for n in (ci.name, ci.hostname if not in_ha else None)
        }:
            if len(name) >= _MIN_NAME:
                (devices if in_ha else clients)[name].append(ci.ci_id)
    return [
        Suggestion(devices[name][0], client, REASON_NAME)
        for name, ids in clients.items()
        if len(devices.get(name, ())) == 1
        for client in ids
    ]


def same_vm_pairs(
    cis: dict[str, ConfigurationItem],
    relationships: list[Relationship],
    *,
    is_vm: Callable[[ConfigurationItem], bool],
    is_machine: Callable[[ConfigurationItem], bool],
) -> list[tuple[str, str]]:
    """Pairs of items that both seem to be the system in one VM.

    A virtual machine runs one system, so a second one is most likely the
    same system from another source (an integration without a MAC address next
    to the router's view). Only one of them becomes one item with the VM; the
    other would stay behind as something that runs on it. Left out: programs
    (``is_machine``), relations made by hand, two devices of one integration,
    different addresses, and more than two candidates.
    """
    on_vm: dict[str, set[str]] = defaultdict(set)
    by_hand: set[str] = set()
    for rel in relationships:
        vm, system = cis.get(rel.to_ci), cis.get(rel.from_ci)
        if (
            rel.type != REL_RUNS_ON
            or vm is None
            or system is None
            or not is_vm(vm)
            or system.ci_class not in _SYSTEM_CLASSES
            or system.disabled
            or not is_machine(system)
        ):
            continue
        on_vm[vm.ci_id].add(system.ci_id)
        if rel.source == SOURCE_MANUAL:
            by_hand.add(system.ci_id)
    pairs: list[tuple[str, str]] = []
    for systems in on_vm.values():
        if len(systems) != 2 or systems & by_hand:
            continue
        a, b = sorted(systems)
        one, two = cis[a], cis[b]
        if set(one.integrations) & set(two.integrations):
            continue
        at_one, at_two = _addresses(one), _addresses(two)
        if at_one and at_two and not at_one & at_two:
            continue
        pairs.append((a, b))
    return pairs


def _addresses(ci: ConfigurationItem) -> set[str]:
    """IP addresses of an item, also the one in its link."""
    host = url_host(ci.configuration_url)
    return {*ci.ip_addresses, *([host] if host and is_ip(host) else [])}


def _norm(text: str | None) -> str:
    return re.sub(r"[^0-9a-z]", "", (text or "").lower())


def _words(*texts: str | None) -> list[str]:
    return re.findall(r"[0-9a-z]+", " ".join(t or "" for t in texts).lower())


def container_kind(
    identifiers: Iterable[tuple[str, ...]],
    name: str | None,
    manufacturer: str | None,
    model: str | None,
) -> str | None:
    """Whether an integration's device is a container or a Compose project.

    Needs two signs: Docker or Podman as the maker (or in the model), and the
    kind itself as a part of the identifier ("...:container:web"), as the
    first word of the name or in the model. Docker itself, or a waste
    container, has only one.
    """
    if not {"docker", "podman"} & set(_words(manufacturer, model)):
        return None
    parts = [
        part
        for ident in identifiers
        for part in re.split(r"[:/]", str(ident[1]).lower())[:-1]
    ]
    head = (_words(name) or [""])[0]
    for words in ([w for p in parts for w in _words(p)], [head], _words(model)):
        if {"compose", "stack"} & set(words):
            return KIND_STACK
        if "container" in words:
            return KIND_CONTAINER
    return None


def container_key(ci: ConfigurationItem) -> tuple[str, str] | None:
    """(kind, name) when an integration's device is a container or project.

    "Container web" and "Compose web" are two different things, so the kind
    must be known: from a leading word in the name, the class, or else the
    maker or model ("Docker Compose").
    """
    head, _, rest = ci.name.strip().partition(" ")
    if rest and (kind := _KIND_WORDS.get(_norm(head))):
        return kind, _norm(rest)
    if ci.ci_class == CLASS_CONTAINER:
        return KIND_CONTAINER, _norm(ci.name)
    kinds = {_KIND_WORDS[w] for w in _words(ci.manufacturer) if w in _KIND_WORDS}
    if not kinds:
        return None
    return KIND_STACK if KIND_STACK in kinds else KIND_CONTAINER, _norm(ci.name)


def connection_suggestions(
    cis: dict[str, ConfigurationItem],
    relationships: list[Relationship],
    made: set[str],
    identity: Callable[[ConfigurationItem], str],
) -> list[Suggestion]:
    """Containers, projects and disks that an integration reports as well.

    ``made``: items HomeCMDB made from a connection. ``identity``: the
    identifiers of an item's Home Assistant devices, as text.
    """
    containers: dict[tuple[str, str], list[str]] = defaultdict(list)
    disks: list[ConfigurationItem] = []
    for ci_id in sorted(made):
        ci = cis.get(ci_id)
        if ci is None:
            continue
        if ci.ci_class == CLASS_CONTAINER and ci.container:
            containers[(KIND_CONTAINER, _norm(ci.name))].append(ci_id)
        elif ci.ci_class == CLASS_APPLICATION and ci.container.get("project"):
            project = _norm(ci.container["project"])
            containers[(KIND_STACK, project)].append(ci_id)
        elif ci.storage.get("device"):
            disks.append(ci)
    if not containers and not disks:
        return []

    up: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel in relationships:
        up[rel.from_ci].append((rel.type, rel.to_ci))

    def machine_of(ci_id: str) -> str | None:
        """The machine under a container, project or disk."""
        current = ci_id
        for _ in range(_MAX_DEPTH):
            step = next(
                (to for kind, to in up[current] if kind == REL_RUNS_ON and to in cis),
                None,
            ) or next(
                (to for kind, to in up[current] if kind == REL_PART_OF and to in cis),
                None,
            )
            if step is None:
                return None
            if cis[step].ci_class not in NOT_A_HOST | {CLASS_CONTAINER}:
                return step
            current = step
        return None

    def on_machine(ci: ConfigurationItem, machine: ConfigurationItem) -> bool:
        """Whether the integration reads this item from that machine."""
        host = url_host(ci.configuration_url)
        if host and (
            host in machine.ip_addresses
            or (not is_ip(host) and short_name(host) == short_name(machine.hostname))
        ):
            return True
        seen = {ci.ci_id}
        todo = [ci.ci_id]
        while todo:
            for kind, to in up[todo.pop()]:
                if kind not in (REL_CONNECTED_TO, REL_RUNS_ON, REL_PART_OF):
                    continue
                if to == machine.ci_id:
                    return True
                if to not in seen:
                    seen.add(to)
                    todo.append(to)
        return False

    machines = {
        i: machine
        for i in [*(i for ids in containers.values() for i in ids)]
        + [d.ci_id for d in disks]
        if (machine := cis.get(machine_of(i) or ""))
    }
    result: list[Suggestion] = []
    for ci in cis.values():
        if (
            ci.ci_id in made
            or not ci.ha_device_id
            or not ci.present_in_ha
            or ci.container
            or ci.storage
        ):
            continue
        key = container_key(ci)
        for other in containers.get(key, ()) if key else ():
            if other in machines and on_machine(ci, machines[other]):
                result.append(Suggestion(ci.ci_id, other, REASON_CONTAINER))
        text = None
        for disk in disks:
            if disk.ci_id not in machines:
                continue
            if text is None:
                text = _norm(identity(ci))
            if _same_disk(ci, text, disk) and on_machine(ci, machines[disk.ci_id]):
                result.append(Suggestion(ci.ci_id, disk.ci_id, REASON_DISK))
    return result


def _same_disk(ci: ConfigurationItem, text: str, disk: ConfigurationItem) -> bool:
    """By serial number, else by model plus device name (sda, nvme0n1)."""
    serial = _norm(disk.serial_number)
    if len(serial) >= _MIN_SERIAL:
        return serial in text or serial == _norm(ci.serial_number)
    model = _norm(disk.model)
    device = str(disk.storage["device"]).rsplit("/", 1)[-1].lower()
    if not model or not device or model not in _norm(f"{ci.name} {ci.model}"):
        return False
    return any(
        re.fullmatch(rf"{re.escape(device)}(p?\d+)?", w) for w in _words(ci.name)
    )
