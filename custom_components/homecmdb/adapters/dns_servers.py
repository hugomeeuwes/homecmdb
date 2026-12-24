"""AdGuard Home and Technitium DNS Server connections, read only.

Unlike Pi-hole 6, neither keeps a table of MAC addresses of everything that
asks for DNS. What they do know:

* When they are also the DHCP server: each lease with MAC, address and host
  name. That puts devices in the inventory, also without a router adapter.
* AdGuard Home: host names of the addresses it saw (reverse DNS, hosts file).
  Those only name devices another source already found at that address.

AdGuard Home has one kind of login (user name and password, HTTP basic
authentication). Technitium has API tokens, which can belong to a user that
may only view; more rights than that are reported.
"""

from __future__ import annotations

from typing import Any, ClassVar

import aiohttp
import voluptuous as vol
from homeassistant.util import dt as dt_util

from .base import (
    CONF_VERIFY_SSL,
    AdapterAuthError,
    AdapterError,
    NetworkClient,
    normalize_mac,
)
from .devices import KIND_NEIGHBORS, DeviceAdapter, DeviceData

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_TOKEN = "token"
TIMEOUT = aiohttp.ClientTimeout(total=20)


def _lease_active(expires: Any) -> bool:
    """Whether a lease still runs; unknown date formats count as running."""
    moment = dt_util.parse_datetime(str(expires)) if expires else None
    return moment is None or dt_util.as_utc(moment) > dt_util.utcnow()


def _add_lease(
    clients: dict[str, NetworkClient],
    mac: str | None,
    ip: str | None,
    hostname: str | None,
    *,
    online: bool,
    static: bool,
) -> None:
    mac = normalize_mac(mac)
    if mac is None or not ip:
        return
    clients.setdefault(mac, NetworkClient(mac=mac)).merge(
        ip=ip,
        hostname=hostname or None,
        online=online,
        static_lease=static,
        seen_in="dhcp",
    )


def parse_adguard_leases(status: dict[str, Any]) -> dict[str, NetworkClient]:
    """Leases of ``GET /control/dhcp/status``; none when its DHCP is off."""
    clients: dict[str, NetworkClient] = {}
    if not status.get("enabled"):
        return clients
    for lease in status.get("leases") or []:
        _add_lease(
            clients,
            lease.get("mac"),
            lease.get("ip"),
            lease.get("hostname"),
            online=_lease_active(lease.get("expires")),
            static=False,
        )
    # A reservation does not tell whether the device is there.
    for lease in status.get("static_leases") or []:
        _add_lease(
            clients,
            lease.get("mac"),
            lease.get("ip"),
            lease.get("hostname"),
            online=False,
            static=True,
        )
    return clients


def parse_adguard_names(payload: dict[str, Any]) -> dict[str, str]:
    """Host name per address, from the clients AdGuard Home found itself."""
    names: dict[str, str] = {}
    for client in payload.get("auto_clients") or []:
        ip, name = client.get("ip"), client.get("name")
        # WHOIS names the owner of an internet address, not a device.
        if ip and name and name != ip and client.get("source") != "WHOIS":
            names[ip] = name
    return names


def parse_technitium_leases(payload: dict[str, Any]) -> dict[str, NetworkClient]:
    """Leases of ``/api/dhcp/leases/list`` per MAC."""
    clients: dict[str, NetworkClient] = {}
    for lease in payload.get("leases") or []:
        _add_lease(
            clients,
            lease.get("hardwareAddress"),
            lease.get("address"),
            lease.get("hostName"),
            online=_lease_active(lease.get("leaseExpires")),
            static=lease.get("type") == "Reserved",
        )
    return clients


def technitium_excess(permissions: dict[str, Any]) -> list[str]:
    """Sections the token may change; HomeCMDB only needs to view."""
    return [
        section
        for section, rights in sorted(permissions.items())
        if isinstance(rights, dict)
        and (rights.get("canModify") or rights.get("canDelete"))
    ]


class _DnsServerAdapter(DeviceAdapter):
    """Shared by the DNS servers: address, certificate check, HTTP errors."""

    kind: ClassVar[str] = KIND_NEIGHBORS

    @classmethod
    def _login_schema(cls, defaults: dict[str, Any]) -> dict[Any, Any]:
        raise NotImplementedError

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, login, certificate check."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                **cls._login_schema(defaults),
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def base_url(self) -> str:
        """http://host when no scheme is given."""
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        return url if "://" in url else f"http://{url}"

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with self.session.request(
                method, f"{self.base_url}{path}", timeout=TIMEOUT, **kwargs
            ) as resp:
                if resp.status in (401, 403):
                    raise AdapterAuthError(f"{self.name} rejected the login")
                if resp.status >= 400:
                    raise AdapterError(f"{self.name} answered HTTP {resp.status}")
                result = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AdapterError(f"Cannot reach {self.name}: {err}") from err
        except ValueError as err:
            raise AdapterError(f"No {self.name} at this address") from err
        if not isinstance(result, dict):
            raise AdapterError(f"No {self.name} at this address")
        return result


class AdGuardHomeAdapter(_DnsServerAdapter):
    """Reads DHCP leases and host names of AdGuard Home."""

    adapter_type: ClassVar[str] = "adguard"
    name: ClassVar[str] = "AdGuard Home"

    @classmethod
    def _login_schema(cls, defaults: dict[str, Any]) -> dict[Any, Any]:
        return {
            vol.Optional(CONF_USERNAME, default=defaults.get(CONF_USERNAME, "")): str,
            vol.Optional(CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")): str,
        }

    async def _get(self, path: str) -> dict[str, Any]:
        username = self.config.get(CONF_USERNAME)
        headers = {}
        if username:
            auth = aiohttp.encode_basic_auth(
                username, self.config.get(CONF_PASSWORD) or ""
            )
            headers["Authorization"] = auth
        return await self._json("GET", f"/control/{path}", headers=headers)

    async def async_get_data(self) -> DeviceData:
        """Read version, DHCP leases and the names of clients."""
        status = await self._get("status")
        if "version" not in status:
            raise AdapterError("No AdGuard Home at this address")
        try:
            dhcp = await self._get("dhcp/status")
        except AdapterAuthError:
            raise
        except AdapterError:
            dhcp = {}  # not every platform has the DHCP server
        return DeviceData(
            kind=KIND_NEIGHBORS,
            name=self.name,
            host=self.host,
            manufacturer="AdGuard",
            model=self.name,
            firmware=status.get("version"),
            clients=parse_adguard_leases(dhcp),
            hostnames=parse_adguard_names(await self._get("clients")),
        )


class TechnitiumAdapter(_DnsServerAdapter):
    """Reads DHCP leases of Technitium DNS Server."""

    adapter_type: ClassVar[str] = "technitium"
    name: ClassVar[str] = "Technitium DNS Server"

    @classmethod
    def _login_schema(cls, defaults: dict[str, Any]) -> dict[Any, Any]:
        return {vol.Required(CONF_TOKEN, default=defaults.get(CONF_TOKEN, "")): str}

    async def _call(self, path: str) -> dict[str, Any]:
        # As form data, so the token does not end up in a log of addresses.
        result = await self._json(
            "POST", f"/api/{path}", data={"token": self.config[CONF_TOKEN]}
        )
        status = result.get("status")
        if status == "ok":
            return result
        if status == "invalid-token":
            raise AdapterAuthError("Technitium rejected the token")
        message = result.get("errorMessage") or "unexpected answer"
        raise AdapterError(f"Technitium: {message}")

    async def async_get_data(self) -> DeviceData:
        """Read version and rights of the token, then the DHCP leases."""
        info = (await self._call("user/session/get")).get("info") or {}
        permissions = info.get("permissions") or {}
        dhcp = permissions.get("DhcpServer")
        if isinstance(dhcp, dict) and not dhcp.get("canView"):
            raise AdapterError(
                "The user of this token may not view the DHCP server"
                " (Administration > Permissions > DhcpServer)"
            )
        leases = (await self._call("dhcp/leases/list")).get("response") or {}
        return DeviceData(
            kind=KIND_NEIGHBORS,
            name=self.name,
            host=self.host,
            manufacturer="Technitium",
            model=self.name,
            firmware=info.get("version"),
            clients=parse_technitium_leases(leases),
            excess_privileges=technitium_excess(permissions),
        )
