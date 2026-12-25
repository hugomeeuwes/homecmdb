"""Who has an IP address now, when the network lists it for several devices.

A router keeps an address for a while after a device left (expired ARP
entries, leases, reservations), and gives it to another device or finds
another device using it. The address then says nothing about the device that
had it before. HomeCMDB matches some items by address (the machine behind an
integration or a connection), so it has to know whose address it is.

* Live evidence decides: a valid ARP entry, or what a wifi system or DHCP
  server says is online.
* Without it, the DHCP lease that runs longest is the newest one.
* Otherwise nobody is known to have it, and nothing is concluded.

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


def live_ips(client: NetworkClient) -> list[str]:
    """IPs a client is using now, by live evidence only."""
    if client.active_ips is not None:
        return client.active_ips
    return client.ips if client.online else []


def _is_ipv4(ip: str) -> bool:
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
    where it sees who uses an address, it beats the other sources.
    """
    claims: dict[str, list[str]] = {}
    for mac, client in sorted(clients.items()):
        if client.upstream:
            continue
        for ip in dict.fromkeys(client.ips):
            if _is_ipv4(ip):
                claims.setdefault(ip, []).append(mac)
    result: dict[str, AddressUse] = {}
    for ip, macs in claims.items():
        if len(macs) < 2:
            continue
        current = [
            m for m in macs if router and m in router and ip in live_ips(router[m])
        ] or [m for m in macs if ip in live_ips(clients[m])]
        if not current:
            leases = sorted(
                (expires, m)
                for m in macs
                if (expires := clients[m].leases.get(ip)) is not None
            )
            if leases and (len(leases) == 1 or leases[-1][0] > leases[-2][0]):
                current = [leases[-1][1]]
        result[ip] = AddressUse(
            ip, current, [m for m in macs if m not in current] if current else []
        )
    return result
