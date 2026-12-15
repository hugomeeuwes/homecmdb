"""TP-Link Easy Smart switch connection (TL-SG105E, TL-SG108E, TL-SG116E,
TL-SG1016DE, TL-SG1024DE, ...), read only, through its web interface.

These switches have no API and no read-only user: HomeCMDB logs in with the
admin account, reads the system page and the port statistics, and logs out
again (the switch allows one logged-in session at a time; logging out frees
the web interface for you). They do not show which MAC addresses are on
which port, so the result is the switch itself and, per port, whether a
cable is connected and at what speed.

Note: the web interface uses plain HTTP, so the password crosses the
network unencrypted. Only use this on a trusted network.
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol

from .base import AdapterAuthError, AdapterError, normalize_mac
from .devices import KIND_SWITCH, DeviceAdapter, DeviceData, PortInfo

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"

TIMEOUT = aiohttp.ClientTimeout(total=15)

LINK_SPEEDS = {
    "0": None,  # link down
    "2": "10M Half",
    "3": "10M Full",
    "4": "100M Half",
    "5": "100M Full",
    "6": "1000M Full",
}


def _array(script: str, name: str) -> list[str]:
    """Values of ``name:[...]`` in the page's JavaScript."""
    match = re.search(rf"{name}\s*:\s*\[(.*?)\]", script, re.DOTALL)
    if match is None:
        return []
    return [v.strip().strip("'\"") for v in match.group(1).split(",") if v.strip()]


def parse_system_info(page: str) -> dict[str, str]:
    """Fields of ``var info_ds`` on SystemInfoRpm.htm."""
    return {
        key: values[0]
        for key in (
            "descriStr",
            "macStr",
            "ipStr",
            "firmwareStr",
            "hardwareStr",
        )
        if (values := _array(page, key))
    }


def parse_ports(page: str) -> list[PortInfo]:
    """Ports from ``max_port_num`` and ``all_info`` on PortStatisticsRpm.htm."""
    match = re.search(r"max_port_num\s*=\s*(\d+)", page)
    if match is None:
        raise AdapterAuthError("No port data: not logged in")
    count = int(match.group(1))
    states = _array(page, "state")
    links = _array(page, "link_status")
    ports: list[PortInfo] = []
    for i in range(count):
        link = links[i] if i < len(links) else "0"
        ports.append(
            PortInfo(
                port=str(i + 1),
                enabled=(states[i] if i < len(states) else "1") == "1",
                link_up=link != "0",
                speed=LINK_SPEEDS.get(link, f"status {link}") if link != "0" else None,
            )
        )
    return ports


class EasySmartSwitchAdapter(DeviceAdapter):
    """Read identity and port status of a TP-Link Easy Smart switch."""

    adapter_type: ClassVar[str] = "tplink_easy_smart"
    name: ClassVar[str] = "TP-Link Easy Smart switch"
    kind: ClassVar[str] = KIND_SWITCH

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, user name and password."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "admin")
                ): str,
                vol.Required(
                    CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")
                ): str,
            }
        )

    @property
    def base_url(self) -> str:
        """The switch URL (http) without trailing slash."""
        url = str(self.config[CONF_URL]).rstrip("/")
        return url if "://" in url else f"http://{url}"

    async def _request(self, method: str, path: str, **kwargs: Any) -> str:
        try:
            async with self.session.request(
                method,
                self.base_url + path,
                headers={"Referer": f"{self.base_url}/"},
                timeout=TIMEOUT,
                **kwargs,
            ) as resp:
                if resp.status != 200:
                    raise AdapterError(f"{path}: HTTP {resp.status}")
                return await resp.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AdapterError(f"{path}: {err}") from err

    async def async_get_data(self) -> DeviceData:
        """Log in, read system info and ports, log out."""
        await self._request(
            "POST",
            "/logon.cgi",
            data={
                "username": self.config[CONF_USERNAME],
                "password": self.config[CONF_PASSWORD],
                "logon": "Login",
            },
        )
        try:
            ports = parse_ports(await self._request("GET", "/PortStatisticsRpm.htm"))
            info = parse_system_info(await self._request("GET", "/SystemInfoRpm.htm"))
        finally:
            try:
                await self._request("GET", "/Logout.htm")
            except AdapterError:
                _LOGGER.debug("Could not log out of %s", self.base_url)
        hardware = info.get("hardwareStr")
        model = info.get("descriStr") or (hardware.split()[0] if hardware else None)
        return DeviceData(
            kind=self.kind,
            name=model or "Switch",
            host=self.host,
            manufacturer="TP-Link",
            model=model,
            firmware=info.get("firmwareStr"),
            hardware_version=hardware,
            mac=normalize_mac(info.get("macStr")),
            ports=ports,
        )
