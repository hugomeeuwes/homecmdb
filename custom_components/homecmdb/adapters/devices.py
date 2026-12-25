"""Generic interface for "connections": logging in on one device for more data.

Besides the router, some devices tell more when HomeCMDB may log in: a
hypervisor knows its virtual machines and which hardware is passed through
to them, a switch knows its ports. A connection adapter reads that and
returns it in a vendor-neutral shape (``DeviceData``). Adding support for
another device means one subclass of ``DeviceAdapter``, registered in
``CONNECTION_ADAPTERS``. Adapters only read.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar
from urllib.parse import urlparse

import aiohttp
import voluptuous as vol

from .base import NetworkClient

#: Kinds of device a connection reads (decides how the data is merged).
KIND_HYPERVISOR = "hypervisor"
KIND_SWITCH = "switch"
#: A source of neighbours (MAC + IPv4/IPv6 addresses), like a DNS server.
KIND_NEIGHBORS = "neighbors"
#: Container engines (Docker) and their containers.
KIND_CONTAINERS = "containers"
#: A network printer (supplies, page counter).
KIND_PRINTER = "printer"
#: A storage system (NAS): disks, file systems, package updates.
KIND_STORAGE = "storage"


@dataclass(slots=True)
class PortInfo:
    """One port of a switch."""

    port: str
    enabled: bool = True
    link_up: bool = False
    speed: str | None = None  # "1000M Full", ...
    # MACs learned on the port (switches with a MAC table; else empty).
    macs: list[str] = field(default_factory=list)
    # LLDP neighbours seen on the port ("name (port)").
    neighbors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PciDevice:
    """A PCI device of a hypervisor host (only those passed through)."""

    pci_id: str  # 0000:01:00.0
    class_code: str | None = None  # 0x020000 = Ethernet controller
    vendor: str | None = None
    device: str | None = None

    @property
    def is_network(self) -> bool:
        """Whether it is a network controller (PCI class 0x02xxxx)."""
        code = (self.class_code or "").lower().removeprefix("0x")
        return code.startswith("02")


@dataclass(slots=True)
class Guest:
    """A virtual machine or container on a hypervisor."""

    guest_id: str  # e.g. the VMID
    name: str
    kind: str  # "vm" or "container"
    node: str
    running: bool | None = None
    state: str | None = None  # running, stopped, paused, ...
    macs: list[str] = field(default_factory=list)  # virtual network cards
    bridges: list[str] = field(default_factory=list)  # host bridges they use
    passthrough: list[PciDevice] = field(default_factory=list)


@dataclass(slots=True)
class HostNic:
    """A network interface of a hypervisor node (physical, bridge, bond)."""

    name: str
    kind: str  # eth, bridge, bond, vlan, ...
    address: str | None = None
    ports: list[str] = field(default_factory=list)  # bridge / bond members
    active: bool | None = None


@dataclass(slots=True)
class Node:
    """A hypervisor node."""

    name: str
    online: bool | None = None
    nics: list[HostNic] = field(default_factory=list)
    # Package updates waiting on the node: [{"package", "installed", "latest"}].
    updates: list[dict[str, str]] = field(default_factory=list)
    # Physical disks: {"device", "model", "vendor", "serial", "size", "smart",
    # "wearout" (% life left, SSDs), "type"}.
    disks: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class DockerHost:
    """One Docker engine (a Portainer environment or the host itself)."""

    key: str  # stable id within the connection
    name: str  # hostname the engine reports
    address: str | None = None  # IP / hostname of the machine
    engine_version: str | None = None
    os: str | None = None
    online: bool | None = None
    platform: str | None = None  # "linux/amd64": picks the image variant


@dataclass(slots=True)
class Container:
    """One container."""

    name: str
    host: str  # DockerHost.key
    image: str | None = None  # repository without tag
    tag: str | None = None
    version: str | None = None  # image version label, else the tag
    running: bool | None = None
    state: str | None = None  # running, exited, ...
    project: str | None = None  # Compose project / stack
    ports: list[int] = field(default_factory=list)  # published ports
    macs: list[str] = field(default_factory=list)  # own MACs (macvlan)
    ips: list[str] = field(default_factory=list)
    network_mode: str | None = None
    image_ref: str | None = None  # as started, e.g. "nginx:1.27" or "x@sha256:..."
    image_id: str | None = None  # local image id (config or index digest)


@dataclass(slots=True)
class DeviceData:
    """What one poll of a connection returned."""

    kind: str
    name: str
    host: str | None = None  # address HomeCMDB used to log in
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    hardware_version: str | None = None
    mac: str | None = None
    # Every MAC of the device itself, when it has more network cards and
    # ``mac`` may not be the one behind ``host``.
    own_macs: list[str] = field(default_factory=list)
    ports: list[PortInfo] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)
    guests: list[Guest] = field(default_factory=list)
    # Neighbours per MAC (KIND_NEIGHBORS), merged like router clients.
    clients: dict[str, NetworkClient] = field(default_factory=dict)
    # Host name per address (KIND_NEIGHBORS): only names devices another
    # source found at that address.
    hostnames: dict[str, str] = field(default_factory=dict)
    serial_number: str | None = None
    # Printers (KIND_PRINTER): [{"name", "kind", "level" (%), "some_left"}].
    supplies: list[dict[str, Any]] = field(default_factory=list)
    page_count: int | None = None
    printer_status: str | None = None
    # Storage (KIND_STORAGE): disks {"device", "model", "vendor", "serial",
    # "size", "smart", "system_disk"}, file systems {"label", "type",
    # "mountpoint", "size", "available", "used_percent"} (optional: "raid",
    # "health" = the status when it is bad, e.g. "degraded"), package updates.
    # A NAS may also run guests, and containers (docker_hosts, containers).
    disks: list[dict[str, Any]] = field(default_factory=list)
    filesystems: list[dict[str, Any]] = field(default_factory=list)
    updates: list[dict[str, str]] = field(default_factory=list)
    # A newer version of the system itself: {"title", "installed", "latest"}.
    system_update: dict[str, str] | None = None
    # Shared folders {"name", "path", "filesystem", "protocols", ...}.
    shares: list[dict[str, Any]] = field(default_factory=list)
    # Container engines and their containers (KIND_CONTAINERS).
    docker_hosts: list[DockerHost] = field(default_factory=list)
    containers: list[Container] = field(default_factory=list)
    # Rights the credentials have but HomeCMDB does not need.
    excess_privileges: list[str] = field(default_factory=list)


class DeviceAdapter(ABC):
    """Base class for connection adapters."""

    #: Unique key stored in the connection's options, e.g. "proxmox".
    adapter_type: ClassVar[str]
    #: Human-readable name shown in the options flow.
    name: ClassVar[str]
    #: What kind of data it returns.
    kind: ClassVar[str]

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Store the HTTP session and the connection's options."""
        self.session = session
        self.config = config

    @property
    def host(self) -> str | None:
        """The host part of the configured URL."""
        url = str(self.config.get("url") or "")
        try:
            return urlparse(url if "://" in url else f"http://{url}").hostname
        except ValueError:
            return None

    @classmethod
    @abstractmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Form fields for the options flow, pre-filled with ``defaults``."""

    @abstractmethod
    async def async_get_data(self) -> DeviceData:
        """Log in, read everything, log out. Also used to test the settings."""
