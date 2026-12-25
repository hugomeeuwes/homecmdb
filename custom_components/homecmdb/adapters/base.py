"""Generic router adapter interface.

A router adapter reads what a router knows about the network (ARP table,
DHCP leases, its own identity) and returns it in a vendor-neutral shape.
HomeCMDB works without any adapter; adding support for another router
means writing one subclass of ``RouterAdapter`` and registering it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol

#: Option shared by HTTP-based adapters (self-signed router certificates).
CONF_VERIFY_SSL = "verify_ssl"


class AdapterError(Exception):
    """The router could not be reached or returned something unexpected."""


class AdapterAuthError(AdapterError):
    """The router rejected the credentials."""


def normalize_mac(mac: str | None) -> str | None:
    """Return a MAC address as lower-case aa:bb:cc:dd:ee:ff, or None."""
    if not mac:
        return None
    hexdigits = "".join(c for c in mac.lower() if c in "0123456789abcdef")
    if len(hexdigits) != 12:
        return None
    return ":".join(hexdigits[i : i + 2] for i in range(0, 12, 2))


def lease_end(value: Any) -> float | None:
    """The end of a lease as a number: epoch seconds, or a date and time."""
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value) or None
    except (TypeError, ValueError):
        pass
    try:
        moment = datetime.fromisoformat(str(value).strip().replace("/", "-"))
    except ValueError:
        return None
    # The router's own clock without a zone: leases are only compared.
    return moment.replace(tzinfo=moment.tzinfo or UTC).timestamp()


@dataclass(slots=True)
class RouterInfo:
    """Identity of the router itself."""

    name: str
    manufacturer: str | None = None
    model: str | None = None
    firmware: str | None = None
    mac: str | None = None
    configuration_url: str | None = None
    # Firmware update waiting on the router (None = cannot tell).
    update_available: bool | None = None
    # Internet connection: {"interface", "status" ("up"/"down"/...),
    # "ipv4", "ipv6", "gateway", "gateway_status" ("online"/"offline"/
    # "loss"/"delay"), "delay_ms", "loss_pct"}; None = cannot tell.
    wan: dict[str, Any] | None = None
    # Router interfaces that face the internet or a provider network (any
    # WAN, also a second one such as an IPTV VLAN), by name and/or id as
    # the client rows report them. Devices seen only there are not part of
    # the home network.
    upstream_interfaces: list[str] = field(default_factory=list)


@dataclass(slots=True)
class NetworkClient:
    """One device the router knows about, merged over all its sources."""

    mac: str
    ips: list[str] = field(default_factory=list)
    hostname: str | None = None
    vendor: str | None = None
    interface: str | None = None
    online: bool = False
    static_lease: bool = False
    # Where the router learned about it: "arp", "dhcp".
    seen_in: list[str] = field(default_factory=list)
    # IPs backed by live evidence (non-expired ARP entry, online lease). None
    # when the source cannot tell; then all ips count while online.
    active_ips: list[str] | None = None
    # An interface of the router itself (e.g. a permanent ARP entry).
    own: bool = False
    # Seen on an upstream (WAN / provider) interface of the router, e.g. a
    # provider gateway: not a device of the home network.
    upstream: bool = False
    # Running DHCP leases: address -> when it ends. Only for comparing leases
    # of one router with each other, so any growing number will do.
    leases: dict[str, float] = field(default_factory=dict)
    # Addresses reserved for this MAC in the DHCP server.
    reserved_ips: list[str] = field(default_factory=list)

    def merge(
        self,
        *,
        ip: str | None = None,
        hostname: str | None = None,
        vendor: str | None = None,
        interface: str | None = None,
        online: bool = False,
        static_lease: bool = False,
        own: bool = False,
        lease_end: float | None = None,
        seen_in: str,
    ) -> None:
        """Add what one source says about this client."""
        if ip and ip not in self.ips:
            self.ips.append(ip)
        if self.active_ips is None:
            self.active_ips = []
        if online and ip and ip not in self.active_ips:
            self.active_ips.append(ip)
        if ip and lease_end:
            self.leases[ip] = max(lease_end, self.leases.get(ip, 0))
        self.hostname = self.hostname or hostname or None
        self.vendor = self.vendor or vendor or None
        self.interface = self.interface or interface or None
        self.online = self.online or online
        self.static_lease = self.static_lease or static_lease
        if ip and static_lease and ip not in self.reserved_ips:
            self.reserved_ips.append(ip)
        self.own = self.own or own
        if seen_in not in self.seen_in:
            self.seen_in.append(seen_in)


@dataclass(slots=True)
class NetworkSnapshot:
    """Everything one poll of the router returned."""

    router: RouterInfo
    clients: dict[str, NetworkClient]  # keyed by normalised MAC


class RouterAdapter(ABC):
    """Base class for router adapters."""

    #: Unique key stored in the config entry options, e.g. "opnsense".
    adapter_type: ClassVar[str]
    #: Human-readable name shown in the options flow.
    name: ClassVar[str]

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Store the HTTP session and the adapter's options."""
        self.session = session
        self.config = config

    @classmethod
    @abstractmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Form fields for the options flow, pre-filled with ``defaults``."""

    @abstractmethod
    async def async_get_router_info(self) -> RouterInfo:
        """Return the router's identity. Also used to test the connection."""

    @abstractmethod
    async def async_get_clients(self) -> dict[str, NetworkClient]:
        """Return all clients the router knows about, keyed by MAC."""

    async def async_excess_privileges(self) -> list[str]:
        """Rights the credentials have but HomeCMDB does not need.

        HomeCMDB only reads; a key with more rights (an admin or root key)
        works, but is a risk if it leaks. Adapters that can tell, return the
        extra rights they found, so HomeCMDB can advise a read-only user.
        """
        return []

    async def async_check_privileges(self) -> dict[str, bool | None]:
        """Each privilege HomeCMDB needs: True = works, False = missing,
        None = not applicable (e.g. that DHCP server is not installed).
        Adapters that cannot tell return an empty dict."""
        return {}

    async def async_get_snapshot(self) -> NetworkSnapshot:
        """Return router info and clients in one go."""
        router = await self.async_get_router_info()
        clients = await self.async_get_clients()
        mark_upstream(router, clients)
        return NetworkSnapshot(router=router, clients=clients)


def mark_upstream(router: RouterInfo, clients: dict[str, NetworkClient]) -> None:
    """Flag clients that sit on an upstream interface or are the WAN gateway."""
    names = {n.strip().lower() for n in router.upstream_interfaces if n}
    gateway = (router.wan or {}).get("gateway")
    for client in clients.values():
        if client.own:
            continue
        if (client.interface and client.interface.strip().lower() in names) or (
            gateway and gateway in client.ips
        ):
            client.upstream = True
