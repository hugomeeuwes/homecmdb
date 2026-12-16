"""Pi-hole connection (v6 API), read only.

Pi-hole keeps a "network table": every device that sent it a DNS query, with
its MAC address (from the ARP/neighbour table of the Pi-hole machine), the
IPv4 and IPv6 addresses it used, host names and the vendor of the MAC. That
fills gaps the router leaves (IPv6 addresses, devices on a segment the
router API does not show) and works without any router adapter.

Login: an app password (Settings > Web interface / API > App password) or
the web password; a Pi-hole without a password needs none. The session is
closed again after each read, because Pi-hole allows only a few sessions.
"""

from __future__ import annotations

import logging
import time
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol

from .base import (
    CONF_VERIFY_SSL,
    AdapterAuthError,
    AdapterError,
    NetworkClient,
    normalize_mac,
)
from .devices import KIND_NEIGHBORS, DeviceAdapter, DeviceData

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_PASSWORD = "password"
TIMEOUT = aiohttp.ClientTimeout(total=20)
#: An address used this recently counts as in use (devices ask DNS often).
ACTIVE_SECONDS = 30 * 60
#: Addresses older than this are left out (Pi-hole keeps them for a year).
MAX_AGE_SECONDS = 7 * 24 * 3600


def parse_devices(payload: dict[str, Any], now: float) -> dict[str, NetworkClient]:
    """Network-table devices of ``GET /api/network/devices`` per MAC."""
    clients: dict[str, NetworkClient] = {}
    for device in payload.get("devices") or []:
        # Devices without a MAC are listed as "ip-<address>": skip those.
        mac = normalize_mac(device.get("hwaddr"))
        if mac is None or mac == "00:00:00:00:00:00":
            continue
        client = NetworkClient(mac=mac)
        for entry in device.get("ips") or []:
            ip = entry.get("ip")
            seen = entry.get("lastSeen") or 0
            if not ip or now - seen > MAX_AGE_SECONDS:
                continue
            client.merge(
                ip=ip,
                hostname=entry.get("name") or None,
                vendor=device.get("macVendor") or None,
                interface=device.get("interface") or None,
                online=now - seen <= ACTIVE_SECONDS,
                seen_in="dns",
            )
        if client.ips:
            clients[mac] = client
    return clients


class PiHoleAdapter(DeviceAdapter):
    """Reads the Pi-hole network table."""

    adapter_type: ClassVar[str] = "pihole"
    name: ClassVar[str] = "Pi-hole"
    kind: ClassVar[str] = KIND_NEIGHBORS

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, (app) password, certificate check."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Optional(
                    CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")
                ): str,
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def base_url(self) -> str:
        """http://host when no scheme is given."""
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        url = url if "://" in url else f"http://{url}"
        return url.removesuffix("/admin")

    async def _request(
        self, method: str, path: str, sid: str | None = None, **kwargs: Any
    ) -> Any:
        headers = {"X-FTL-SID": sid} if sid else {}
        try:
            async with self.session.request(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                timeout=TIMEOUT,
                **kwargs,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError("Pi-hole rejected the password")
                if resp.status == 404:
                    raise AdapterError(
                        "No Pi-hole v6 API at this address (Pi-hole 5 is not supported)"
                    )
                if resp.status >= 400:
                    raise AdapterError(f"Pi-hole answered HTTP {resp.status}")
                if resp.status == 204:
                    return None
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AdapterError(f"Cannot reach Pi-hole: {err}") from err

    async def _login(self) -> str | None:
        """A session id, or None when Pi-hole has no password."""
        password = str(self.config.get(CONF_PASSWORD) or "")
        result = await self._request("POST", "/api/auth", json={"password": password})
        session = (result or {}).get("session") or {}
        if not session.get("valid"):
            raise AdapterAuthError(
                session.get("message") or "Pi-hole rejected the password"
            )
        return session.get("sid")

    async def async_get_data(self) -> DeviceData:
        """Log in, read the network table and version, log out."""
        sid = await self._login()
        try:
            devices = await self._request(
                "GET",
                "/api/network/devices",
                sid,
                params={"max_devices": 1000, "max_addresses": 25},
            )
            try:
                version = await self._request("GET", "/api/info/version", sid)
            except AdapterError:
                version = None
        finally:
            if sid:
                try:
                    await self._request("DELETE", "/api/auth", sid)
                except AdapterError as err:
                    _LOGGER.debug("Pi-hole logout failed: %s", err)
        core = ((version or {}).get("version") or {}).get("core") or {}
        firmware = (core.get("local") or {}).get("version")
        return DeviceData(
            kind=KIND_NEIGHBORS,
            name="Pi-hole",
            host=self.host,
            manufacturer="Pi-hole",
            model="Pi-hole",
            firmware=firmware,
            clients=parse_devices(devices or {}, time.time()),
        )
