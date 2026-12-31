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


#: A list in the page's JavaScript, such as ``link_status:[6,0,5]``.
_LIST_FIELD = re.compile(r"(\w+)\s*:\s*\[([^\]]*)\]")
#: One entry of such a list: a quoted text or a bare number.
_LIST_ENTRY = re.compile(r"""(["'])(.*?)\1|([^\s,"']+)""")


def _list_fields(page: str) -> dict[str, list[str]]:
    """All lists in the page by field name; the first of a name counts."""
    fields: dict[str, list[str]] = {}
    for name, body in _LIST_FIELD.findall(page):
        fields.setdefault(
            name, [text or bare for _, text, bare in _LIST_ENTRY.findall(body)]
        )
    return fields


def parse_system_info(page: str) -> dict[str, str]:
    """Fields of ``var info_ds`` on SystemInfoRpm.htm."""
    fields = _list_fields(page)
    return {
        key: values[0]
        for key in (
            "descriStr",
            "macStr",
            "ipStr",
            "firmwareStr",
            "hardwareStr",
        )
        if (values := fields.get(key))
    }


def parse_ports(page: str) -> list[PortInfo]:
    """Ports from ``max_port_num`` and ``all_info`` on PortStatisticsRpm.htm."""
    match = re.search(r"max_port_num\s*=\s*(\d+)", page)
    if match is None:
        raise AdapterAuthError("No port data: not logged in")
    count = int(match.group(1))
    fields = _list_fields(page)
    states = fields.get("state", [])
    links = fields.get("link_status", [])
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


class SwitchError(AdapterAuthError):
    """The switch refused the login, with a reason code for the settings."""

    def __init__(self, code: str, message: str) -> None:
        """``code``: rejected, blocked, busy, timeout, restored, encrypted."""
        super().__init__(message)
        self.code = code


#: Words in the login page of firmware that encrypts the password first.
ENCRYPTED_MARKERS = (
    "encryptType",
    "cryp_new",
    "plain_password",
    "g_tid",
    "securityEncode",
)

# logonInfo[0] in the login answer (from the switch's own login page).
_LOGON_ERRORS = {
    "1": ("rejected", "The user name or password is wrong"),
    "2": ("blocked", "This user may not log in (too many failed attempts?)"),
    "3": ("busy", "The maximum number of logged-in users is reached"),
    "4": ("busy", "The maximum number of logged-in users is reached"),
    "5": ("timeout", "The session timed out"),
    "6": ("restored", "The switch was reset and asks for a new password"),
}


def logon_error(page: str) -> str | None:
    """The error type in ``logonInfo`` of a login page, if any."""
    match = re.search(r"logonInfo\s*=\s*(?:new\s+Array\s*\(|\[)\s*['\"]?(\d+)", page)
    return match.group(1) if match else None


def is_login_page(page: str) -> bool:
    """Whether the switch answered with its login page."""
    return logon_error(page) is not None or "logon.cgi" in page


def check_login_page(page: str) -> None:
    """Refuse before sending the password when the login would not work.

    After a factory reset a login would set a new password; firmware that
    encrypts the password is not supported (yet).
    """
    if not is_login_page(page):
        return  # still logged in from this address: fine
    if logon_error(page) == "6":
        code, message = _LOGON_ERRORS["6"]
        raise SwitchError(code, message)
    scripts = " ".join(
        re.findall(r"<script[^>]*>(.*?)</script>", page, re.DOTALL | re.IGNORECASE)
    )
    srcs = " ".join(re.findall(r"<script[^>]*src=[\"']([^\"']+)", page, re.IGNORECASE))
    if any(m in scripts or m in srcs for m in ENCRYPTED_MARKERS):
        raise SwitchError(
            "encrypted", "This firmware encrypts the login; not supported yet"
        )


def raise_for_logon(page: str) -> None:
    """Raise the reason when the login answer reports an error."""
    err = logon_error(page)
    if err and err != "0":
        code, message = _LOGON_ERRORS.get(err, ("rejected", f"Login error {err}"))
        raise SwitchError(code, message)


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

    async def _request(
        self,
        cookies: dict[str, str],
        method: str,
        path: str,
        referer: str = "/",
        **kwargs: Any,
    ) -> str:
        headers = {"Referer": f"{self.base_url}{referer}"}
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        try:
            async with self.session.request(
                method,
                self.base_url + path,
                headers=headers,
                timeout=TIMEOUT,
                **kwargs,
            ) as resp:
                if resp.status != 200:
                    raise AdapterError(f"{path}: HTTP {resp.status}")
                # Kept here, not in the shared cookie jar (which also
                # ignores cookies from an IP address).
                cookies.update({k: m.value for k, m in resp.cookies.items()})
                return await resp.text(errors="replace")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AdapterError(f"{path}: {err}") from err

    async def async_get_data(self) -> DeviceData:
        """Log in, read system info and ports, log out.

        Firmware differs per hardware version: older versions remember the
        logged-in IP address, newer ones hand out a session cookie, which is
        kept for this poll only. A failed login is never retried within one
        poll, so a wrong password cannot lock the account.
        """
        cookies: dict[str, str] = {}
        # The start page tells the login variant before sending anything.
        check_login_page(await self._request(cookies, "GET", "/"))
        answer = await self._request(
            cookies,
            "POST",
            "/logon.cgi",
            referer="/Logout.htm",
            data={
                "username": self.config[CONF_USERNAME],
                "password": self.config[CONF_PASSWORD],
                "logon": "Login",
            },
        )
        raise_for_logon(answer)
        try:
            page = await self._request(cookies, "GET", "/PortStatisticsRpm.htm")
            if is_login_page(page):
                raise SwitchError("rejected", "The switch did not accept the login")
            ports = parse_ports(page)
            info = parse_system_info(
                await self._request(cookies, "GET", "/SystemInfoRpm.htm")
            )
        finally:
            try:
                await self._request(cookies, "GET", "/Logout.htm")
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
