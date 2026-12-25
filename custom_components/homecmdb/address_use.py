"""Who has an IP address now, when the network lists it for several devices.

A router keeps an address for a while after a device left (expired ARP
entries, leases, reservations), and gives it to another device or finds
another device using it. The address then says nothing about the device that
had it before. HomeCMDB matches some items by address (the machine behind an
integration or a connection), so it has to know whose address it is.

* The running DHCP lease names the owner; of two leases the one that ends last.
* A device that uses the address without that lease (a fixed address set on the
  device itself) is demonstrably there as well: then both have a claim, and the
  address is disputed. The lease alone would take a working address off it.
* Without a lease, whoever is seen using it (ARP, a wifi system) has it.
* Without that, the one it is reserved for. Otherwise nothing is concluded.

This module is pure logic on plain data, so it is easy to test.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field

from .adapters.base import NetworkClient


@dataclass(slots=True)
class AddressUse:
    """One IPv4 address that the network lists for several MACs."""

    ip: str
    current: list[str] = field(default_factory=list)  # MACs that have it now
    former: list[str] = field(default_factory=list)  # MACs that do not (any more)
    leased: str | None = None  # MAC with the running lease
    disputed: bool = False  # another device than the lease's owner uses it


def live_ips(client: NetworkClient) -> list[str]:
    """IPs a client is using now, by live evidence only."""
    if client.active_ips is not None:
        return client.active_ips
    return client.ips if client.online else []


def is_ipv4(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).version == 4
    except ValueError:
        return False


def shared_addresses(
    clients: Mapping[str, NetworkClient],
    router: Mapping[str, NetworkClient] | None = None,
) -> dict[str, AddressUse]:
    """Addresses that more than one MAC claims, and who has them now.

    ``clients``: everything known, per MAC. ``router``: the router's own view;
    where it sees who uses an address, it beats other live sources.
    """
    claims: dict[str, list[str]] = {}
    for mac, client in sorted(clients.items()):
        if client.upstream:
            continue
        for ip in dict.fromkeys(client.ips):
            if is_ipv4(ip):
                claims.setdefault(ip, []).append(mac)
    result: dict[str, AddressUse] = {}
    for ip, macs in claims.items():
        if len(macs) < 2:
            continue
        live = [
            m for m in macs if router and m in router and ip in live_ips(router[m])
        ] or [m for m in macs if ip in live_ips(clients[m])]
        leased = _newest_lease(ip, macs, clients)
        reserved = [m for m in macs if ip in clients[m].reserved_ips]
        if leased:
            current = [leased, *(m for m in live if m != leased)]
        elif live:
            current = live
        else:
            current = reserved if len(reserved) == 1 else []
        result[ip] = AddressUse(
            ip,
            current,
            [m for m in macs if m not in current] if current else [],
            leased,
            bool(leased and live and leased not in live),
        )
    return result


def _newest_lease(
    ip: str, macs: list[str], clients: Mapping[str, NetworkClient]
) -> str | None:
    """The MAC whose lease ends last; None without a lease or when equal."""
    leases = sorted((clients[m].leases[ip], m) for m in macs if ip in clients[m].leases)
    if not leases or (len(leases) > 1 and leases[-1][0] == leases[-2][0]):
        return None
    return leases[-1][1]
