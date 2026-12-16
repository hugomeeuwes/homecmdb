"""IP address overview (IPAM): which addresses are in use per subnet.

Built on request from what HomeCMDB already knows: the router snapshot
(ARP table, DHCP leases and reservations) and the IP addresses of CIs from
Home Assistant or entered by hand. Nothing is stored and nothing is
scanned.

Subnets are not hard-coded: every private IPv4 address falls in a /24
unless the user lists larger or smaller subnets in the options
(e.g. ``192.168.0.0/23``).
"""

from __future__ import annotations

import ipaddress
from typing import Any

from .adapters.base import NetworkClient, NetworkSnapshot
from .models import ConfigurationItem

DEFAULT_PREFIX = 24
#: Free blocks listed per subnet (the rest is only counted).
MAX_FREE_RANGES = 40

# How an address is assigned.
KIND_ROUTER = "router"  # an interface of the router itself
KIND_RESERVED = "reserved"  # DHCP reservation (static lease)
KIND_DHCP = "dhcp"  # dynamic DHCP lease
KIND_FIXED = "fixed"  # seen on the network, but without a lease
KIND_KNOWN = "known"  # only known from Home Assistant or entered by hand


def parse_subnets(text: str | list[str] | None) -> list[ipaddress.IPv4Network]:
    """Parse "192.168.1.0/24, 10.0.0.0/16" (invalid parts are skipped)."""
    if not text:
        return []
    parts = text if isinstance(text, list) else text.replace(";", ",").split(",")
    nets: list[ipaddress.IPv4Network] = []
    for part in parts:
        try:
            net = ipaddress.ip_network(part.strip(), strict=False)
        except ValueError:
            continue
        if isinstance(net, ipaddress.IPv4Network) and net not in nets:
            nets.append(net)
    # Most specific first, so an address lands in the smallest subnet.
    return sorted(nets, key=lambda n: -n.prefixlen)


def _ipv4(ip: str) -> ipaddress.IPv4Address | None:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if (
        not isinstance(addr, ipaddress.IPv4Address)
        or not addr.is_private
        or addr.is_loopback
        or addr.is_link_local
    ):
        return None
    return addr


def subnet_of(ip: str, subnets: list[ipaddress.IPv4Network]) -> str | None:
    """Subnet of a private IPv4 address: a configured one, else its /24."""
    addr = _ipv4(ip)
    if addr is None:
        return None
    net = next((n for n in subnets if addr in n), None) or ipaddress.ip_network(
        f"{addr}/{DEFAULT_PREFIX}", strict=False
    )
    return str(net)


def _kind(client: NetworkClient) -> str:
    if client.own:
        return KIND_ROUTER
    if client.static_lease:
        return KIND_RESERVED
    if "dhcp" in client.seen_in:
        return KIND_DHCP
    return KIND_FIXED


def build_ipam(
    cis: dict[str, ConfigurationItem],
    snapshot: NetworkSnapshot | None,
    *,
    subnets: list[ipaddress.IPv4Network] | None = None,
    conflicts: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return one entry per subnet with its addresses and free blocks."""
    subnets = subnets or []
    conflicts = conflicts or set()
    ci_by_mac = {
        iface.address.lower(): ci
        for ci in cis.values()
        for iface in ci.interfaces
        if iface.kind == "mac"
    }
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()  # (ip, ci_id or mac)

    if snapshot is not None:
        for mac, client in snapshot.clients.items():
            live = client.active_ips if client.active_ips is not None else None
            ci = ci_by_mac.get(mac)
            for ip in client.ips:
                if _ipv4(ip) is None:
                    continue
                online = ip in live if live is not None else client.online
                rows.append(
                    {
                        "ip": ip,
                        "ci_id": ci.ci_id if ci else None,
                        "name": ci.name if ci else (client.hostname or mac),
                        "mac": mac,
                        "hostname": client.hostname,
                        "kind": _kind(client),
                        "online": online,
                    }
                )
                seen.add((ip, ci.ci_id if ci else mac))
    for ci in cis.values():
        if ci.stale:
            continue
        for ip in ci.ip_addresses:
            if _ipv4(ip) is None or (ip, ci.ci_id) in seen:
                continue
            seen.add((ip, ci.ci_id))
            rows.append(
                {
                    "ip": ip,
                    "ci_id": ci.ci_id,
                    "name": ci.name,
                    "mac": None,
                    "hostname": ci.hostname,
                    "kind": KIND_KNOWN,
                    "online": ci.online,
                }
            )

    by_net: dict[ipaddress.IPv4Network, list[dict[str, Any]]] = {}
    for row in rows:
        addr = ipaddress.IPv4Address(row["ip"])
        net = next((n for n in subnets if addr in n), None) or ipaddress.ip_network(
            f"{addr}/{DEFAULT_PREFIX}", strict=False
        )
        by_net.setdefault(net, []).append(row)
    for net in subnets:
        by_net.setdefault(net, [])

    result: list[dict[str, Any]] = []
    for net in sorted(by_net):
        entries = sorted(
            by_net[net], key=lambda r: (ipaddress.IPv4Address(r["ip"]), r["name"])
        )
        holders: dict[str, set[str]] = {}
        for row in entries:
            holders.setdefault(row["ip"], set()).add(row["ci_id"] or row["mac"])
        for row in entries:
            # Two different devices claim the address (now or recently).
            row["shared"] = len(holders[row["ip"]]) > 1
            row["conflict"] = row["ip"] in conflicts
        used = {ipaddress.IPv4Address(ip) for ip in holders}
        hosts = _host_range(net)
        free_ranges, free = _free_ranges(hosts, used)
        counts: dict[str, int] = {}
        for row in entries:
            counts[row["kind"]] = counts.get(row["kind"], 0) + 1
        result.append(
            {
                "subnet": str(net),
                "configured": net in subnets,
                "size": hosts[1] - hosts[0] + 1 if hosts else 0,
                "used": len(used),
                "free": free,
                "online": len({r["ip"] for r in entries if r["online"]}),
                "by_kind": counts,
                "conflicts": len({r["ip"] for r in entries if r["conflict"]}),
                "free_ranges": free_ranges,
                "addresses": entries,
            }
        )
    return result


def _host_range(net: ipaddress.IPv4Network) -> tuple[int, int] | None:
    """First and last usable address as integers."""
    first, last = int(net.network_address), int(net.broadcast_address)
    if net.prefixlen < 31:
        first, last = first + 1, last - 1
    return (first, last) if first <= last else None


def _free_ranges(
    hosts: tuple[int, int] | None, used: set[ipaddress.IPv4Address]
) -> tuple[list[list[str]], int]:
    """Free blocks [first, last] (at most MAX_FREE_RANGES) and the free count."""
    if hosts is None:
        return [], 0
    first, last = hosts
    taken = sorted(int(a) for a in used if first <= int(a) <= last)
    ranges: list[list[str]] = []
    free = 0
    start = first
    for value in [*taken, last + 1]:
        if value > start:
            free += value - start
            if len(ranges) < MAX_FREE_RANGES:
                ranges.append(
                    [
                        str(ipaddress.IPv4Address(start)),
                        str(ipaddress.IPv4Address(value - 1)),
                    ]
                )
        start = value + 1
    return ranges, free
