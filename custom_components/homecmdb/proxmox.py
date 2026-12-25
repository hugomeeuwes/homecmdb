"""Layered CIs for Proxmox VE, from the Proxmox VE integration in HA.

The integration (``proxmoxve``, core or the custom one) creates a device per
node, VM, container and storage, with the guests linked to their node. From
that HomeCMDB builds the stack:

    hardware (the physical host)  <- runs_on -  hypervisor (Proxmox node)
    hypervisor  <- runs_on -  virtual machine / container / storage
    VM  <- runs_on -  what the network or HA knows under the same name

The physical host is the network CI that has the address HA uses to reach
Proxmox (found by the router); without a router a hardware CI is made for it.
Nothing here needs extra credentials: it only reads the HA registries.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from homeassistant.helpers import device_registry as dr

from .const import (
    CLASS_CONTAINER,
    CLASS_HYPERVISOR,
    CLASS_SERVICE,
    CLASS_VIRTUAL_MACHINE,
)

DOMAIN_PROXMOX = "proxmoxve"
SOURCE_PROXMOX = "proxmox"

KIND_NODE = "node"
KIND_VM = "vm"
KIND_CONTAINER = "container"
KIND_STORAGE = "storage"

KIND_CLASS = {
    KIND_NODE: CLASS_HYPERVISOR,
    KIND_VM: CLASS_VIRTUAL_MACHINE,
    KIND_CONTAINER: CLASS_CONTAINER,
    KIND_STORAGE: CLASS_SERVICE,
}

# Tokens in the device identifier (core: "<entry>_vm_101") or model.
_TOKENS = (
    (KIND_STORAGE, ("_storage_", "storage")),
    (KIND_CONTAINER, ("_lxc_", "_container_", "lxc", "container")),
    (KIND_VM, ("_vm_", "_qemu_", "qemu", "vm")),
    (KIND_NODE, ("_node_", "node")),
)


def proxmox_kind(identifiers: set[tuple[str, str]], model: str | None) -> str | None:
    """Node, vm, container or storage for a Proxmox VE device, else None."""
    idents = [i.lower() for d, i in identifiers if d == DOMAIN_PROXMOX]
    if not idents:
        return None
    for kind, tokens in _TOKENS:
        if any(t in i for i in idents for t in tokens if t.startswith("_")):
            return kind
    model_l = (model or "").lower()
    for kind, tokens in _TOKENS:
        if any(t == model_l for t in tokens if not t.startswith("_")):
            return kind
    return None


@dataclass(slots=True)
class ProxmoxDevice:
    """A Proxmox VE device as HomeCMDB sees it."""

    ci_id: str
    kind: str
    device: dr.DeviceEntry
    host: str | None  # address HA uses to reach Proxmox (nodes only)


def host_matches(host: str | None, ips: list[str], hostname: str | None) -> bool:
    """Whether a CI is the machine behind the configured Proxmox address."""
    if not host:
        return False
    host = host.strip().lower()
    try:
        return str(ipaddress.ip_address(host)) in ips
    except ValueError:
        pass
    short = host.split(".")[0]
    return bool(hostname) and hostname.lower().split(".")[0] == short


def name_variants(name: str | None) -> set[str]:
    """Short forms of a name: case and domain ignored, and for "A (b)" both
    "a" and "b" (e.g. "OMV (openmediavault.lan)")."""
    if not name:
        return set()
    parts = [name]
    if (m := re.match(r"^(.*?)\s*\((.+)\)\s*$", name)) is not None:
        parts = [m.group(1), m.group(2)]
    return {short for p in parts if (short := p.strip().lower().split(".")[0])}


def same_name(a: str | None, b: str | None) -> bool:
    """Names that clearly refer to the same system (case, domain ignored)."""
    return bool(name_variants(a) & name_variants(b))


def other_machine(guest_macs: set[str], macs: set[str], *, passthrough: bool) -> bool:
    """Whether the MACs prove that an item is not this guest.

    A guest with a network card of the host passed through also has a MAC the
    hypervisor does not know, so there a difference proves nothing.
    """
    return bool(guest_macs and macs and not passthrough and guest_macs.isdisjoint(macs))


def url_host(url: str | None) -> str | None:
    """The host of a URL (e.g. a device's configuration URL)."""
    if not url:
        return None
    try:
        return urlparse(url).hostname
    except ValueError:
        return None
