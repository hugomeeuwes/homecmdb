"""pfSense router adapter, through the REST API package (pfrest.org, v2).

pfSense has no REST API of its own. The community package
``pfSense-pkg-RESTAPI`` adds one, with API keys that have the rights of the
user they belong to and a switch that makes the whole API read only. This
adapter sends GET requests only.

Needed: the version, the ARP table and the DHCP leases (ISC or Kea, the
package hides the difference). Optional: host name, interfaces and gateways
(internet connection).
"""

from __future__ import annotations

import asyncio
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
    lease_end,
    normalize_mac,
)
from .opnsense import parse_wan, upstream_interfaces

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_API_KEY = "api_key"
TIMEOUT = aiohttp.ClientTimeout(total=20)

VERSION = "system/version"
HOSTNAME = "system/hostname"
ARP = "diagnostics/arp_table"
LEASES = "status/dhcp_server/leases"
INTERFACES = "status/interfaces"
GATEWAYS = "status/gateways"

#: Shown in the privilege test, in this order.
CHECKS = (
    ("System version", VERSION),
    ("ARP table", ARP),
    ("DHCP leases", LEASES),
    ("Host name (optional)", HOSTNAME),
    ("Interface status (internet connection, optional)", INTERFACES),
    ("Gateway status (internet connection, optional)", GATEWAYS),
)
#: Pages HomeCMDB never needs: a key that can read them has too many rights.
EXCESS_PROBES = (("Firewall rules", "firewall/rules"), ("Users", "users"))


class _NotAvailable(Exception):
    """The endpoint does not exist, or the key may not use it."""

    def __init__(self, path: str, status: int) -> None:
        """Keep the HTTP status: 403 = no privilege, 404 = not there."""
        super().__init__(f"{path}: HTTP {status}")
        self.status = status


def interface_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Interface status in the shape ``parse_wan`` reads."""
    return [
        {
            "identifier": row.get("name"),
            "description": row.get("descr"),
            "device": row.get("hwif"),
            "status": row.get("status"),
            "addr4": row.get("ipaddr"),
            "addr6": row.get("ipaddrv6"),
            "gateways": [g for g in (row.get("gateway"), row.get("gatewayv6")) if g],
        }
        for row in rows
    ]


def gateway_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gateway monitoring in the shape ``parse_wan`` reads.

    pfSense says "online" with the detail (loss, delay) in ``substatus``.
    The monitored address is the gateway itself unless changed.
    """
    result = []
    for row in rows:
        status = str(row.get("status") or "")
        if status == "online":
            status = str(row.get("substatus") or "none")
        result.append(
            {
                "address": row.get("monitorip"),
                "status": status,
                "delay": row.get("delay"),
                "loss": row.get("loss"),
            }
        )
    return result


def parse_clients(
    arp: list[dict[str, Any]], leases: list[dict[str, Any]]
) -> dict[str, NetworkClient]:
    """Merge the ARP table and the DHCP leases into one client per MAC."""
    clients: dict[str, NetworkClient] = {}
    for row in arp:
        if (mac := normalize_mac(row.get("mac_address"))) is None:
            continue
        hostname = row.get("hostname")
        clients.setdefault(mac, NetworkClient(mac=mac)).merge(
            ip=row.get("ip_address"),
            hostname=None if hostname == "?" else hostname,
            interface=row.get("interface"),
            online=str(row.get("expires") or "").lower() != "expired",
            # pfSense lists its own interfaces as permanent entries.
            own=row.get("permanent") is True,
            seen_in="arp",
        )
    for row in leases:
        if (mac := normalize_mac(row.get("mac"))) is None:
            continue
        active = str(row.get("active_status") or "").lower()
        static = active == "static"
        if active and active not in ("active", "static"):
            continue
        clients.setdefault(mac, NetworkClient(mac=mac)).merge(
            ip=row.get("ip"),
            hostname=row.get("hostname"),
            interface=row.get("if"),
            # "active/online" or "idle/offline"
            online="online" in str(row.get("online_status") or "").lower(),
            static_lease=static,
            lease_end=lease_end(row.get("ends")),
            seen_in="dhcp",
        )
    return clients


class PfSenseAdapter(RouterAdapter):
    """Read router identity, ARP table and DHCP leases from pfSense."""

    adapter_type: ClassVar[str] = "pfsense"
    name: ClassVar[str] = "pfSense"

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """URL, API key and certificate check."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "https://")): str,
                vol.Required(CONF_API_KEY, default=defaults.get(CONF_API_KEY, "")): str,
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
                f"{self.base_url}/api/v2/{path}",
                headers={"X-API-Key": self.config[CONF_API_KEY]},
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError("pfSense rejected the API key")
                if resp.status in (403, 404):
                    raise _NotAvailable(path, resp.status)
                if resp.status != 200:
                    raise AdapterError(f"{path}: HTTP {resp.status}")
                result = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"{path}: {err}") from err
        if not isinstance(result, dict) or "data" not in result:
            raise AdapterError(f"{path}: not the pfSense REST API")
        return result["data"]

    async def _rows(self, path: str) -> list[dict[str, Any]]:
        """Rows of a list endpoint, or [] when it is not available."""
        try:
            data = await self._get(path)
        except _NotAvailable as err:
            _LOGGER.debug("Skipping pfSense endpoint %s", err)
            return []
        return [row for row in data or [] if isinstance(row, dict)]

    async def _optional(self, path: str) -> Any:
        """Extra information: any failure means it is left out."""
        try:
            return await self._get(path)
        except (_NotAvailable, AdapterError):
            return None

    async def async_get_router_info(self) -> RouterInfo:
        """Return the router's identity and its internet connection."""
        try:
            version = await self._get(VERSION)
        except _NotAvailable as err:
            if err.status == 403:
                raise AdapterAuthError("The API key may not read the version") from err
            raise AdapterError("The pfSense REST API package is not installed") from err
        hostname, interfaces, gateways = await asyncio.gather(
            self._optional(HOSTNAME),
            self._optional(INTERFACES),
            self._optional(GATEWAYS),
        )
        interfaces = interface_rows(interfaces or [])
        gateways = gateway_rows(gateways or [])
        return RouterInfo(
            name=(hostname or {}).get("hostname") or "pfSense",
            manufacturer="Netgate",
            model="pfSense",
            firmware=(version or {}).get("version"),
            configuration_url=self.base_url,
            wan=parse_wan(interfaces, gateways),
            upstream_interfaces=upstream_interfaces(interfaces, gateways),
        )

    async def async_get_clients(self) -> dict[str, NetworkClient]:
        """ARP table and DHCP leases."""
        arp, leases = await asyncio.gather(self._rows(ARP), self._rows(LEASES))
        return parse_clients(arp, leases)

    async def async_check_privileges(self) -> dict[str, bool | None]:
        """Whether the key can read each page (None = does not exist)."""
        result: dict[str, bool | None] = {}
        for label, path in CHECKS:
            try:
                await self._get(path)
            except _NotAvailable as err:
                result[label] = False if err.status == 403 else None
            except AdapterAuthError:
                raise
            except AdapterError:
                result[label] = False
            else:
                result[label] = True
        return result

    async def async_excess_privileges(self) -> list[str]:
        """Try to read pages HomeCMDB never needs."""
        found: list[str] = []
        for label, path in EXCESS_PROBES:
            try:
                await self._get(path)
            except _NotAvailable:
                continue
            except AdapterError:
                return []  # cannot tell now; try again later
            found.append(label)
        return found
