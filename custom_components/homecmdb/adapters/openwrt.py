"""OpenWrt router adapter (ubus over HTTP, the API LuCI itself uses).

Logs in with a user name and password (``session.login``), then only reads:

* ``system board``: model and OpenWrt version;
* ``luci-rpc getDHCPLeases``: DHCPv4/v6 leases with host names;
* ``luci-rpc getHostHints``: every host the router knows (MAC, IPv4/IPv6);
* ``file read /proc/net/arp``: the ARP table (who is online);
* ``iwinfo devices`` / ``iwinfo assoclist``: wifi clients of the router's
  own radios (optional);
* ``uci get dhcp``: static leases (optional).

Works with root, but a read-only user is better: see ``ACL_EXAMPLE`` and
the README. Calls the user may not make are skipped; the privilege test
shows which ones work, and rights to change things are reported.
"""

from __future__ import annotations

import logging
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
    normalize_mac,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"

TIMEOUT = aiohttp.ClientTimeout(total=20)
NO_SESSION = "0" * 32

# ubus status codes (result[0]).
UBUS_OK = 0
UBUS_NOT_FOUND = (2, 3, 4)  # invalid command / argument, method not found
UBUS_PERMISSION_DENIED = 6

ARP_FILE = "/proc/net/arp"
ARP_COMPLETE = 0x2

#: Rights HomeCMDB does not need: (label, scope, object, function).
EXCESS_PROBES: tuple[tuple[str, str, str, str], ...] = (
    ("uci set (change settings)", "ubus", "uci", "set"),
    ("file write", "ubus", "file", "write"),
    ("file exec (run commands)", "ubus", "file", "exec"),
    ("system reboot", "ubus", "system", "reboot"),
)

#: rpcd ACL for a read-only user, e.g. /usr/share/rpcd/acl.d/homecmdb.json.
ACL_EXAMPLE = {
    "homecmdb": {
        "description": "HomeCMDB read-only access",
        "read": {
            "ubus": {
                "system": ["board"],
                "luci-rpc": ["getDHCPLeases", "getHostHints"],
                "iwinfo": ["devices", "assoclist"],
                "file": ["read"],
                "uci": ["get"],
            },
            "file": {ARP_FILE: ["read"]},
            "uci": ["dhcp"],
        },
    }
}


class _Denied(Exception):
    """The user may not make this call (or it does not exist)."""

    def __init__(self, code: int) -> None:
        """Keep the ubus status code."""
        super().__init__(f"ubus status {code}")
        self.code = code


def parse_arp(text: str) -> list[tuple[str, str, bool, str | None]]:
    """(ip, mac, complete, device) per line of /proc/net/arp."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        mac = normalize_mac(parts[3])
        if mac is None or mac == "00:00:00:00:00:00":
            continue
        try:
            complete = bool(int(parts[2], 16) & ARP_COMPLETE)
        except ValueError:
            complete = False
        rows.append((parts[0], mac, complete, parts[5] if len(parts) > 5 else None))
    return rows


class OpenWrtAdapter(RouterAdapter):
    """Read identity, hosts, ARP table, leases and wifi clients from OpenWrt."""

    adapter_type: ClassVar[str] = "openwrt"
    name: ClassVar[str] = "OpenWrt"

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Store the HTTP session and options; log in on first use."""
        super().__init__(session, config)
        self._sid: str | None = None

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """URL, user name, password and certificate check."""
        return vol.Schema(
            {
                vol.Required(
                    CONF_URL, default=defaults.get(CONF_URL, "http://192.168.1.1")
                ): str,
                vol.Required(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "homecmdb")
                ): str,
                vol.Required(
                    CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")
                ): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def endpoint(self) -> str:
        """The ubus URL."""
        url = str(self.config[CONF_URL]).rstrip("/")
        if "://" not in url:
            url = f"http://{url}"
        return url.removesuffix("/ubus") + "/ubus"

    async def _rpc(self, sid: str, obj: str, method: str, args: dict) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "call",
            "params": [sid, obj, method, args],
        }
        try:
            async with self.session.post(
                self.endpoint,
                json=payload,
                timeout=TIMEOUT,
                ssl=bool(self.config.get(CONF_VERIFY_SSL, False)),
            ) as resp:
                if resp.status in (401, 403):
                    raise AdapterAuthError(f"OpenWrt refused access ({resp.status})")
                if resp.status != 200:
                    raise AdapterError(f"OpenWrt answered HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"Cannot reach OpenWrt: {err}") from err
        if not isinstance(body, dict):
            raise AdapterError("Unexpected answer from OpenWrt")
        if error := body.get("error"):
            # -32002 = session expired or no access at all.
            if isinstance(error, dict) and error.get("code") == -32002:
                raise _Denied(UBUS_PERMISSION_DENIED)
            raise AdapterError(f"OpenWrt: {error}")
        result = body.get("result")
        if not isinstance(result, list) or not result:
            raise AdapterError("Unexpected answer from OpenWrt")
        if result[0] != UBUS_OK:
            raise _Denied(int(result[0]))
        return result[1] if len(result) > 1 else {}

    async def _login(self) -> str:
        try:
            data = await self._rpc(
                NO_SESSION,
                "session",
                "login",
                {
                    "username": self.config.get(CONF_USERNAME, ""),
                    "password": self.config.get(CONF_PASSWORD, ""),
                },
            )
        except _Denied as err:
            raise AdapterAuthError(
                "OpenWrt rejected the user name or password"
            ) from err
        sid = data.get("ubus_rpc_session") if isinstance(data, dict) else None
        if not sid:
            raise AdapterAuthError("OpenWrt gave no session")
        return sid

    async def _call(self, obj: str, method: str, args: dict | None = None) -> Any:
        """Call with the session; log in again once when it expired."""
        if self._sid is None:
            self._sid = await self._login()
        try:
            return await self._rpc(self._sid, obj, method, args or {})
        except _Denied as err:
            if err.code != UBUS_PERMISSION_DENIED:
                raise
            # Sessions expire (default 5 minutes): try once with a new one.
            self._sid = await self._login()
            return await self._rpc(self._sid, obj, method, args or {})

    async def _optional(self, obj: str, method: str, args: dict | None = None) -> Any:
        try:
            return await self._call(obj, method, args)
        except _Denied:
            return None

    async def async_get_router_info(self) -> RouterInfo:
        """Return the router's identity."""
        try:
            board = await self._call("system", "board")
        except _Denied as err:
            raise AdapterAuthError("The user may not read 'system board'") from err
        release = board.get("release") or {}
        version = release.get("version")
        return RouterInfo(
            name=board.get("hostname") or "OpenWrt",
            manufacturer=release.get("distribution") or "OpenWrt",
            model=board.get("model") or board.get("board_name"),
            firmware=version,
            configuration_url=str(self.config[CONF_URL]).rstrip("/"),
        )

    async def async_get_clients(self) -> dict[str, NetworkClient]:
        """Hosts, ARP table, DHCP leases and wifi clients, merged per MAC."""
        clients: dict[str, NetworkClient] = {}

        def client(mac: str) -> NetworkClient:
            return clients.setdefault(mac, NetworkClient(mac=mac))

        leases = await self._optional("luci-rpc", "getDHCPLeases") or {}
        for lease in leases.get("dhcp_leases") or []:
            if (mac := normalize_mac(lease.get("macaddr"))) is None:
                continue
            expires = lease.get("expires")
            client(mac).merge(
                ip=lease.get("ipaddr"),
                hostname=lease.get("hostname"),
                seen_in="dhcp",
                online=False,
                static_lease=expires is False or expires == -1,
                # Seconds left.
                lease_end=expires if isinstance(expires, int) and expires > 0 else None,
            )
        for lease in leases.get("dhcp6_leases") or []:
            if (mac := normalize_mac(lease.get("macaddr"))) is None:
                continue
            for ip in lease.get("ip6addrs") or [lease.get("ip6addr")]:
                if ip:
                    client(mac).merge(
                        ip=str(ip).split("/")[0],
                        hostname=lease.get("hostname"),
                        seen_in="dhcp",
                    )

        for mac in await self._static_macs():
            if mac in clients:
                clients[mac].static_lease = True

        hints = await self._optional("luci-rpc", "getHostHints") or {}
        for raw_mac, hint in hints.items():
            if (mac := normalize_mac(raw_mac)) is None or not isinstance(hint, dict):
                continue
            ips = [*(hint.get("ipaddrs") or []), *(hint.get("ip6addrs") or [])]
            for ip in ips or [None]:
                client(mac).merge(ip=ip, hostname=hint.get("name"), seen_in="hints")

        arp = await self._optional("file", "read", {"path": ARP_FILE})
        for ip, mac, complete, device in parse_arp((arp or {}).get("data") or ""):
            client(mac).merge(ip=ip, interface=device, online=complete, seen_in="arp")

        for mac in await self._wifi_macs():
            client(mac).merge(online=True, seen_in="wifi")
        return clients

    async def _static_macs(self) -> set[str]:
        data = await self._optional("uci", "get", {"config": "dhcp", "type": "host"})
        macs: set[str] = set()
        for section in ((data or {}).get("values") or {}).values():
            raw = section.get("mac") if isinstance(section, dict) else None
            for value in raw if isinstance(raw, list) else str(raw or "").split():
                if mac := normalize_mac(value):
                    macs.add(mac)
        return macs

    async def _wifi_macs(self) -> set[str]:
        devices = (await self._optional("iwinfo", "devices") or {}).get("devices")
        macs: set[str] = set()
        for device in devices or []:
            data = await self._optional("iwinfo", "assoclist", {"device": device})
            for row in (data or {}).get("results") or []:
                if mac := normalize_mac(row.get("mac")):
                    macs.add(mac)
        return macs

    async def async_check_privileges(self) -> dict[str, bool | None]:
        """Whether each needed call works."""
        checks = {
            "system board": ("system", "board", {}),
            "luci-rpc getHostHints": ("luci-rpc", "getHostHints", {}),
            "file read /proc/net/arp": ("file", "read", {"path": ARP_FILE}),
            "luci-rpc getDHCPLeases (DHCP)": ("luci-rpc", "getDHCPLeases", {}),
        }
        result: dict[str, bool | None] = {}
        for label, (obj, method, args) in checks.items():
            try:
                await self._call(obj, method, args)
            except _Denied as err:
                result[label] = None if err.code in UBUS_NOT_FOUND else False
            else:
                result[label] = True
        return result

    async def async_excess_privileges(self) -> list[str]:
        """Rights to change things, asked with ``session access`` (no change)."""
        if self._sid is None:
            self._sid = await self._login()
        found = []
        for label, scope, obj, function in EXCESS_PROBES:
            try:
                data = await self._rpc(
                    self._sid,
                    "session",
                    "access",
                    {
                        "ubus_rpc_session": self._sid,
                        "scope": scope,
                        "object": obj,
                        "function": function,
                    },
                )
            except _Denied:
                continue
            if isinstance(data, dict) and data.get("access"):
                found.append(label)
        return found
