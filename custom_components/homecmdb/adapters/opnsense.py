"""OPNsense router adapter (REST API with an API key and secret).

Uses read-only endpoints only. Needed privileges for the API user:
"Lobby: Dashboard", "Diagnostics: ARP Table" and the leases page of the
DHCP server in use ("Status: DHCP leases" or, from 26.1, "Services: ISC
DHCPv4: Leases"; "Services: DHCP: Kea(v4)"; "Services: Dnsmasq DNS/DHCP:
Settings"). DHCP servers that are not installed or not permitted are
skipped silently. A key with more rights (root) is reported as a problem
with advice to make a read-only user.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol

from .base import (
    CONF_VERIFY_SSL,
    AdapterAuthError,
    AdapterError,
    NetworkClient,
    RouterAdapter,
    RouterInfo,
    lease_end,
    normalize_mac,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_API_SECRET = "api_secret"

TIMEOUT = aiohttp.ClientTimeout(total=20)

#: Read-only pages HomeCMDB does not use, with the privilege that opens them.
#: If the key can read one, the API user has more rights than needed.
EXCESS_PROBES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Firewall: Rules",
        ("/api/firewall/filter/search_rule", "/api/firewall/filter/searchRule"),
    ),
    ("System: Status", ("/api/core/system/status",)),
)

# Newer firmware (25.7+) uses snake_case actions, older firmware camelCase.
SYSTEM_INFO_PATHS = (
    "/api/diagnostics/system/system_information",
    "/api/diagnostics/system/systemInformation",
)
ARP_PATHS = (
    "/api/diagnostics/interface/search_arp",
    "/api/diagnostics/interface/searchArp",
)
# IPv6 neighbours (optional: only adds IPv6 addresses to known MACs).
NDP_PATHS = (
    "/api/diagnostics/interface/search_ndp",
    "/api/diagnostics/interface/searchNdp",
)
# One entry per DHCP server; the first path that exists is used.
DHCP_LEASE_PATHS = (
    ("/api/dhcpv4/leases/search_lease", "/api/dhcpv4/leases/searchLease"),
    ("/api/kea/leases4/search",),
    ("/api/dnsmasq/leases/search",),
)

# Host names entered by hand in the DNS server (optional, read only): they
# name devices better than what the devices tell DHCP, and name devices
# with a fixed address that never ask for a lease.
UNBOUND_OVERRIDE_PATHS = (
    "/api/unbound/settings/search_host_override",
    "/api/unbound/settings/searchHostOverride",
)
DNSMASQ_HOST_PATHS = (
    "/api/dnsmasq/settings/search_host",
    "/api/dnsmasq/settings/searchHost",
)

# Internet connection (optional): interfaces overview (WAN address, link)
# and gateway monitoring (online, delay, loss).
INTERFACE_INFO_PATHS = (
    "/api/interfaces/overview/interfaces_info",
    "/api/interfaces/overview/interfacesInfo",
)
GATEWAY_STATUS_PATHS = ("/api/routes/gateway/status",)

DHCP_LEASE_NAMES = (
    "Status: DHCP leases (ISC)",
    "Services: DHCP: Kea(v4)",
    "Services: Dnsmasq DNS/DHCP: Settings",
)

_VERSION_RE = re.compile(r"OPNsense\s+(\S+?)(?:-\w+)?$")


class _NotAvailable(Exception):
    """Endpoint does not exist or the API user may not use it."""

    def __init__(self, message: str, status: int | None = None) -> None:
        """Keep the HTTP status: 403 = no privilege, 404 = not installed."""
        super().__init__(message)
        self.status = status


class OPNsenseAdapter(RouterAdapter):
    """Read router identity, ARP table and DHCP leases from OPNsense."""

    adapter_type: ClassVar[str] = "opnsense"
    name: ClassVar[str] = "OPNsense"

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """URL, API key/secret and certificate check."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "https://")): str,
                vol.Required(CONF_API_KEY, default=defaults.get(CONF_API_KEY, "")): str,
                vol.Required(
                    CONF_API_SECRET, default=defaults.get(CONF_API_SECRET, "")
                ): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def base_url(self) -> str:
        """The router URL without trailing slash."""
        return str(self.config[CONF_URL]).rstrip("/")

    async def _get(self, path: str) -> Any:
        try:
            async with self.session.get(
                self.base_url + path,
                auth=aiohttp.BasicAuth(
                    self.config[CONF_API_KEY], self.config[CONF_API_SECRET]
                ),
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError("OPNsense rejected the API key")
                if resp.status in (403, 404):
                    raise _NotAvailable(f"{path}: HTTP {resp.status}", resp.status)
                if resp.status != 200:
                    raise AdapterError(f"{path}: HTTP {resp.status}")
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"{path}: {err}") from err

    async def _get_first(self, paths: tuple[str, ...]) -> Any:
        """GET the first of several equivalent paths that exists."""
        forbidden = False
        for path in paths:
            try:
                return await self._get(path)
            except _NotAvailable as err:
                forbidden = forbidden or err.status == 403
                continue
        raise _NotAvailable(paths[0], 403 if forbidden else 404)

    async def async_check_privileges(self) -> dict[str, bool | None]:
        """Whether each needed privilege works (None = not installed)."""
        result: dict[str, bool | None] = {}
        checks = (
            ("Lobby: Dashboard", SYSTEM_INFO_PATHS),
            ("Diagnostics: ARP Table", ARP_PATHS),
            ("Diagnostics: NDP Table (IPv6, optional)", NDP_PATHS),
            (
                "Status: Interfaces (internet connection, optional)",
                INTERFACE_INFO_PATHS,
            ),
            ("System: Gateways (internet connection, optional)", GATEWAY_STATUS_PATHS),
            (
                "Services: Unbound DNS: Edit Host and Domain Override (optional)",
                UNBOUND_OVERRIDE_PATHS,
            ),
            (
                "Services: Dnsmasq DNS/DHCP: Settings (host names, optional)",
                DNSMASQ_HOST_PATHS,
            ),
            *zip(DHCP_LEASE_NAMES, DHCP_LEASE_PATHS, strict=True),
        )
        for label, paths in checks:
            try:
                await self._get_first(paths)
            except _NotAvailable as err:
                result[label] = False if err.status == 403 else None
            else:
                result[label] = True
        return result

    async def async_get_router_info(self) -> RouterInfo:
        """Return the router's identity."""
        try:
            data = await self._get_first(SYSTEM_INFO_PATHS)
        except _NotAvailable as err:
            raise AdapterAuthError(
                "API user lacks the 'Lobby: Dashboard' privilege"
            ) from err
        firmware = None
        for line in data.get("versions") or []:
            if match := _VERSION_RE.match(str(line).strip()):
                firmware = match.group(1)
                break
        # "updates" is a dashboard text: the English one says whether the
        # last firmware check found updates (other languages: unknown).
        updates = str(data.get("updates") or "").lower()
        update_available = (
            True
            if "pending updates" in updates
            else False
            if "check for updates" in updates
            else None
        )
        interfaces, gateways = await asyncio.gather(
            self._safe_rows(INTERFACE_INFO_PATHS),
            self._safe_gateways(),
        )
        return RouterInfo(
            name=data.get("name") or "OPNsense",
            update_available=update_available,
            wan=parse_wan(interfaces, gateways),
            upstream_interfaces=upstream_interfaces(interfaces, gateways),
            manufacturer="Deciso",
            model="OPNsense",
            firmware=firmware,
            configuration_url=self.base_url,
        )

    async def async_excess_privileges(self) -> list[str]:
        """Probe a few harmless read-only pages that HomeCMDB never needs.

        A key that can read them belongs to a user with more rights than
        needed (often root, or a user with "All pages").
        """
        found: list[str] = []
        for privilege, paths in EXCESS_PROBES:
            try:
                await self._get_first(paths)
            except _NotAvailable:
                continue
            except AdapterError:
                return []  # cannot tell now; try again later
            found.append(privilege)
        return found

    async def async_get_clients(self) -> dict[str, NetworkClient]:
        """Merge ARP table and DHCP leases into one client per MAC."""
        clients: dict[str, NetworkClient] = {}

        def client_for(mac: str | None) -> NetworkClient | None:
            mac = normalize_mac(mac)
            if mac is None:
                return None
            return clients.setdefault(mac, NetworkClient(mac=mac))

        results = await asyncio.gather(
            self._safe_rows(ARP_PATHS),
            self._safe_rows(NDP_PATHS),
            self._safe_rows(UNBOUND_OVERRIDE_PATHS),
            self._safe_rows(DNSMASQ_HOST_PATHS),
            *(self._safe_rows(paths) for paths in DHCP_LEASE_PATHS),
        )
        arp_rows, ndp_rows, unbound_rows, dnsmasq_rows, *lease_sets = results

        for row in arp_rows:
            if (client := client_for(row.get("mac"))) is None:
                continue
            hostname = row.get("hostname")
            client.merge(
                ip=row.get("ip"),
                hostname=None if hostname in ("?", "") else hostname,
                vendor=row.get("manufacturer"),
                interface=row.get("intf_description") or row.get("intf"),
                online=not _truthy(row.get("expired")),
                # OPNsense lists its own interfaces as permanent entries.
                own=_truthy(row.get("permanent")),
                seen_in="arp",
            )

        # IPv6 neighbours: addresses only. Whether a device is online stays
        # with ARP and leases (NDP entries linger and include the router's
        # own link-local addresses).
        for row in ndp_rows:
            if (client := client_for(row.get("mac"))) is None:
                continue
            client.merge(
                ip=str(row.get("ip") or "").split("%")[0] or None,
                vendor=row.get("manufacturer"),
                interface=row.get("intf_description") or row.get("intf"),
                seen_in="ndp",
            )

        # OPNsense calls a dynamic lease "online" when its address is in use,
        # also when another device uses it now, and a reservation when its
        # device is there, also on another address. ARP tells who has what.
        user_of: dict[str, set[str]] = {}
        for mac, client in clients.items():
            for ip in client.active_ips or []:
                user_of.setdefault(ip, set()).add(mac)
        on_network = set().union(*user_of.values())

        for rows in lease_sets:
            for row in rows:
                # Newer versions list what the reservation matched: ["hwaddr"].
                static = "static" in (row.get("type"), row.get("lease_type")) or (
                    bool(reserved)
                    if isinstance(reserved := row.get("is_reserved"), list)
                    else _truthy(reserved)
                )
                running = _lease_running(row)
                if not running and not static:
                    continue
                if (client := client_for(row.get("mac") or row.get("hwaddr"))) is None:
                    continue
                ip = row.get("address")
                seen_elsewhere = ip in user_of or client.mac in on_network
                client.merge(
                    ip=ip,
                    hostname=row.get("hostname"),
                    vendor=row.get("man"),
                    interface=row.get("if_descr") or row.get("if"),
                    online=row.get("status") == "online"
                    and (client.mac in user_of.get(ip, ()) or not seen_elsewhere),
                    static_lease=static,
                    lease_end=lease_end(row.get("expire") or row.get("ends"))
                    if running
                    else None,
                    seen_in="dhcp",
                )
        apply_dns_names(clients, dns_names(unbound_rows, dnsmasq_rows))
        return clients

    async def _safe_gateways(self) -> list[dict[str, Any]]:
        """Gateway monitoring items, or [] when not available."""
        try:
            data = await self._get_first(GATEWAY_STATUS_PATHS)
        except (_NotAvailable, AdapterError):
            return []
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items or [] if isinstance(i, dict)]

    async def _safe_rows(self, paths: tuple[str, ...]) -> list[dict[str, Any]]:
        """Rows of a search endpoint, or [] when it is not available."""
        try:
            data = await self._get_first(paths)
        except _NotAvailable:
            _LOGGER.debug("Skipping unavailable OPNsense endpoint %s", paths[0])
            return []
        if isinstance(data, dict):
            data = data.get("rows", [])
        return [row for row in data if isinstance(row, dict)]


def _lease_running(row: dict[str, Any]) -> bool:
    """Whether a lease is in force.

    ISC names a state; Kea numbers it (0 = in use, 1 = declined, 2 = expired)
    and keeps old leases in its list for a while. Kea and dnsmasq give the end
    as epoch seconds; ISC's is a local time, there the state is enough.
    """
    state = row.get("state")
    if isinstance(state, str) and not state.isdigit():
        if state.lower() in ("expired", "free", "released", "abandoned", "reset"):
            return False
    elif state not in (None, "") and int(state) != 0:
        return False
    try:
        expire = float(row.get("expire") or 0)
    except (TypeError, ValueError):
        return True
    return not expire or expire > time.time()


def _number(text: Any) -> float | None:
    match = re.match(r"\s*([0-9.]+)", str(text or ""))
    return float(match.group(1)) if match else None


def parse_wan(
    interfaces: list[dict[str, Any]], gateways: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The internet connection: the interface called WAN (else the first
    with a gateway) and the state of its gateway monitor."""
    if not interfaces and not gateways:
        return None
    wan = next(
        (i for i in interfaces if str(i.get("identifier") or "").lower() == "wan"),
        None,
    ) or next((i for i in interfaces if i.get("gateways")), None)
    result: dict[str, Any] = {}
    gateway_ips: list[str] = []
    if wan is not None:
        gateway_ips = [str(g) for g in wan.get("gateways") or []]
        result.update(
            {
                "interface": wan.get("description") or wan.get("identifier"),
                "status": wan.get("status"),
                "ipv4": str(wan.get("addr4") or "").split("/")[0] or None,
                "ipv6": str(wan.get("addr6") or "").split("/")[0] or None,
                "gateway": gateway_ips[0] if gateway_ips else None,
            }
        )
    gateway = next(
        (g for g in gateways if str(g.get("address")) in gateway_ips), None
    ) or next((g for g in gateways if g.get("status") != "force_down"), None)
    if gateway is not None:
        status = str(gateway.get("status") or "")
        result["gateway_status"] = {
            "none": "online",
            "down": "offline",
            "force_down": "offline",
        }.get(status, status or None)
        result["delay_ms"] = _number(gateway.get("delay"))
        result["loss_pct"] = _number(gateway.get("loss"))
        result.setdefault("gateway", gateway.get("address"))
    return {k: v for k, v in result.items() if v not in (None, "")} or None


_WAN_NAME_RE = re.compile(r"(^|[^a-z])wan", re.IGNORECASE)


def upstream_interfaces(
    interfaces: list[dict[str, Any]], gateways: list[dict[str, Any]]
) -> list[str]:
    """Names and ids of interfaces towards the internet or a provider.

    An interface counts when it has a gateway of its own (LAN interfaces
    have none), when a monitored gateway sits on it, or when its id or name
    says WAN (wan, opt2 "WAN_TV", ...). The ARP/NDP rows give the name
    (intf_description) or the id (intf), so both are returned.
    """
    gateway_ifaces = {
        str(g.get("interface") or "").lower() for g in gateways if g.get("interface")
    }
    names: list[str] = []
    for iface in interfaces:
        ident = str(iface.get("identifier") or "")
        descr = str(iface.get("description") or "")
        device = str(iface.get("device") or "")
        if (
            iface.get("gateways")
            or _WAN_NAME_RE.search(ident)
            or _WAN_NAME_RE.search(descr)
            or {ident.lower(), descr.lower(), device.lower()} & gateway_ifaces
        ):
            names += [n for n in (ident, descr, device) if n and n not in names]
    return names


def dns_names(
    unbound_rows: list[dict[str, Any]], dnsmasq_rows: list[dict[str, Any]]
) -> dict[str, str]:
    """Host name per IP address from DNS host overrides (first one wins).

    Unbound: hostname + server (A/AAAA records only; wildcards skipped).
    Dnsmasq: host + ip (one or more addresses).
    """
    names: dict[str, str] = {}

    def add(host: Any, addresses: Any) -> None:
        host = str(host or "").strip()
        if not host or "*" in host:
            return
        if isinstance(addresses, str):
            addresses = addresses.replace(";", ",").split(",")
        for address in addresses or []:
            if address := str(address).strip():
                names.setdefault(address, host)

    for row in unbound_rows:
        if "enabled" in row and not _truthy(row.get("enabled")):
            continue
        rr = str(row.get("rr") or "A").strip().upper()
        if not rr.startswith("A"):  # "A (IPv4 address)", "AAAA (...)"; not MX
            continue
        add(row.get("hostname"), row.get("server") or row.get("value"))
    for row in dnsmasq_rows:
        add(row.get("host") or row.get("hostname"), row.get("ip"))
    return names


def apply_dns_names(clients: dict[str, NetworkClient], names: dict[str, str]) -> None:
    """A name entered in the DNS server beats the name a device gave DHCP."""
    if not names:
        return
    for client in clients.values():
        for ip in client.ips:
            if (name := names.get(ip)) is not None:
                client.hostname = name
                break


def _truthy(value: Any) -> bool:
    return value in (True, 1, "1", "true", "yes")
