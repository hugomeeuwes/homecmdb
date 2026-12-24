"""QNAP (QTS and QuTS hero), read only, with a user name and password.

QNAP documents the login. The rest uses the calls of the NAS's own web
interface, the same ones Home Assistant's QNAP integration uses. Since QTS
5.1 an ordinary account with the delegated role *System Monitoring* is
enough; it cannot change anything. HomeCMDB logs out after each read.

Containers and virtual machines are not read: the current versions of
Container Station and Virtualization Station have no documented API. A
Docker or Portainer connection shows the containers.
"""

from __future__ import annotations

import base64
import logging
import re
import xml.etree.ElementTree as ET
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol
from homeassistant.helpers import selector

from .base import CONF_VERIFY_SSL, AdapterAuthError, AdapterError, normalize_mac
from .devices import KIND_STORAGE, DeviceAdapter, DeviceData
from .nas import SlowCache, disk_health, is_virtual_disk, percent_used, text, to_int

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
TIMEOUT = aiohttp.ClientTimeout(total=30)

LOGIN = "authLogin.cgi"
LOGOUT = "authLogout.cgi"
SYSTEM = ("management/manaRequest.cgi", {"subfunc": "sysinfo", "hd": "no"})
VOLUMES = (
    "management/chartReq.cgi",
    {"chart_func": "disk_usage", "disk_select": "all", "include": "all"},
)
DRIVES = ("disk/qsmart.cgi", {"func": "all_hd_data"})
VOLUME_STATES = ("disk/disk_manage.cgi", {"func": "extra_get", "extra_vol_index": "1"})
FIRMWARE = ("sys/sysRequest.cgi", {"subfunc": "firm_update"})

#: ``vol_status`` of a volume whose RAID misses a drive.
DEGRADED = -5
#: ``errorValue`` of a refused login.
LOGIN_ERRORS = {
    -3: "the password has expired",
    -4: "the password has expired",
}
#: First version with delegated roles for ordinary accounts.
ROLES_SINCE = (5, 1)
_UNITS = {"KB": 1, "MB": 2, "GB": 3, "TB": 4, "PB": 5}


def parse_xml(body: bytes) -> ET.Element:
    """The answer as XML. Entities are refused: QNAP does not use them."""
    if b"<!ENTITY" in body:
        raise AdapterError("This does not look like a QNAP")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as err:
        raise AdapterError("This does not look like a QNAP") from err
    if root.tag != "QDocRoot":
        raise AdapterError("This does not look like a QNAP")
    return root


def _get(node: ET.Element | None, tag: str) -> str | None:
    """Text of the first element with this name, at any depth."""
    return text(node.findtext(f".//{tag}")) if node is not None else None


def _numbers(version: str | None) -> tuple[int, ...]:
    """ "h5.1.0.2424 Build 20230601" -> (5, 1, 0, 2424)."""
    first = (version or "").split(maxsplit=1)
    return tuple(int(n) for n in re.findall(r"\d+", first[0])) if first else ()


def parse_version(system: ET.Element) -> str | None:
    """ "5.1.0.2418", or "5.1.0" when the NAS does not tell the last part."""
    firmware = system.find(".//firmware")
    version, number = _get(firmware, "version"), _get(firmware, "number")
    if version and number and len(_numbers(version)) == 3:
        return f"{version}.{number}"
    return version


def newer_version(root: ET.Element | None, installed: str | None) -> str | None:
    """The version the NAS found ("none" or "error" otherwise)."""
    answer = _get(root, "newVersion")
    numbers = _numbers(answer)
    if not answer or len(numbers) < 2 or numbers == _numbers(installed):
        return None
    return answer.split()[0]


def parse_size(value: Any) -> int | None:
    """ "3.64 TB" -> bytes (QNAP counts in 1024s)."""
    found = re.match(r"([\d.]+)\s*([KMGTP]B)", str(value or "").strip(), re.IGNORECASE)
    if not found:
        return None
    try:
        return int(float(found[1]) * 1024 ** _UNITS[found[2].upper()])
    except ValueError:
        return None


def parse_disks(root: ET.Element | None) -> list[dict[str, Any]]:
    """Drives; empty bays have no model."""
    result = []
    for entry in root.iter("entry") if root is not None else ():
        number, model = _get(entry, "HDNo"), _get(entry, "Model")
        if not number or not model or not model.strip("- "):
            continue
        ssd = _get(entry, "hd_is_ssd")
        health = (_get(entry, "Health") or "").strip("- ")
        result.append(
            {
                "device": f"disk {number}",
                "model": model,
                "vendor": None,
                "serial": _get(entry, "Serial"),
                "size": parse_size(_get(entry, "Capacity")),
                "smart": None if is_virtual_disk(model) else disk_health(health),
                "type": None if ssd is None else "HDD" if ssd == "0" else "SSD",
            }
        )
    return result


def degraded_volumes(root: ET.Element | None) -> set[str]:
    """Labels of the volumes whose RAID is degraded."""
    if root is None:
        return set()
    return {
        label
        for node in root.iter()
        if to_int(node.findtext("vol_status")) == DEGRADED
        and (label := text(node.findtext("vol_label")))
    }


def parse_volumes(
    root: ET.Element, degraded: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Volumes as file systems, and the shared folders on them."""
    labels = {
        number: _get(volume, "volumeLabel") or f"Volume {number}"
        for volume in root.iter("volume")
        if (number := _get(volume, "volumeValue"))
    }
    filesystems = []
    shares: dict[str, dict[str, Any]] = {}
    for usage in root.iter("volumeUse"):
        number = _get(usage, "volumeValue")
        if number not in labels:  # reserved for the system
            continue
        label = labels[number]
        size, free = to_int(_get(usage, "total_size")), to_int(_get(usage, "free_size"))
        filesystems.append(
            {
                "label": label,
                "device": f"volume {number}",
                "type": None,
                "mountpoint": None,
                "size": size,
                "available": free,
                "used_percent": percent_used(size, size - free)
                if size and free is not None
                else None,
                "health": "degraded" if label in degraded else None,
            }
        )
        for folder in usage.iter("folder_element"):
            if name := _get(folder, "sharename"):
                shares[name] = {
                    "name": name,
                    "path": f"/share/{name}",
                    "filesystem": label,
                    "protocols": [],
                }
    return filesystems, list(shares.values())


class QnapAdapter(DeviceAdapter):
    """System, drives, volumes, shared folders and firmware of a QNAP."""

    adapter_type: ClassVar[str] = "qnap"
    name: ClassVar[str] = "QNAP"
    kind: ClassVar[str] = KIND_STORAGE

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Start without remembered answers."""
        super().__init__(session, config)
        self._slow = SlowCache()

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, user and password."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "")
                ): str,
                vol.Required(
                    CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, False)
                ): bool,
            }
        )

    @property
    def base_url(self) -> str:
        """https unless the address says otherwise."""
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        return url if "://" in url else f"https://{url}"

    async def _request(
        self, path: str, params: dict[str, str], *, post: bool = False
    ) -> ET.Element:
        """One call, as XML."""
        kwargs = {"data": params} if post else {"params": params}
        try:
            async with self.session.request(
                "POST" if post else "GET",
                f"{self.base_url}/cgi-bin/{path}",
                timeout=TIMEOUT,
                **kwargs,
            ) as resp:
                if resp.status >= 400:
                    raise AdapterError(f"QNAP answered HTTP {resp.status}")
                return parse_xml(await resp.read())
        except (aiohttp.ClientError, TimeoutError) as err:
            raise AdapterError(
                f"Cannot reach the QNAP: {err or type(err).__name__}"
            ) from err

    async def _login(self) -> tuple[str, bool]:
        """Session id, and whether the account is an administrator."""
        password = str(self.config.get(CONF_PASSWORD) or "")
        answer = await self._request(
            LOGIN,
            {
                "user": str(self.config.get(CONF_USERNAME) or ""),
                "pwd": base64.b64encode(password.encode()).decode(),
            },
            post=True,  # keeps the password out of the NAS's web log
        )
        sid = _get(answer, "authSid")
        if _get(answer, "authPassed") == "1" and sid:
            return sid, _get(answer, "isAdmin") == "1"
        if _get(answer, "need_2sv") == "1":
            reason = "this account uses 2-step verification"
        else:
            reason = LOGIN_ERRORS.get(
                to_int(_get(answer, "errorValue")) or 0, "wrong user name or password"
            )
        raise AdapterAuthError(f"QNAP refused the login: {reason}")

    async def async_get_data(self) -> DeviceData:
        """Log in, read everything, log out."""
        sid, admin = await self._login()

        async def call(what: tuple[str, dict[str, str]]) -> ET.Element:
            path, params = what
            answer = await self._request(path, {**params, "sid": sid})
            if _get(answer, "authPassed") == "0":
                raise AdapterAuthError(
                    "This QNAP account may not read the system; give it the"
                    " delegated role System Monitoring"
                )
            return answer

        async def optional(what: tuple[str, dict[str, str]]) -> ET.Element | None:
            """A call that may fail without stopping the rest."""
            try:
                return await call(what)
            except AdapterError as err:
                _LOGGER.debug("%s: %s", what[0], err)
                return None

        try:
            system = await call(SYSTEM)
            volumes = await call(VOLUMES)
            drives = await optional(DRIVES)
            states = await optional(VOLUME_STATES)
            firmware = await self._slow.get("firmware", lambda: optional(FIRMWARE))
        finally:
            try:
                await self._request(LOGOUT, {"sid": sid, "del_user_session": "2"})
            except AdapterError as err:
                _LOGGER.debug("Logout: %s", err)

        model = _get(system, "displayModelName") or _get(system, "modelName")
        name = _get(system, "server_name") or _get(system, "hostname")
        if not model and not name:
            raise AdapterError("The QNAP did not tell its model")
        version = parse_version(system)
        latest = newer_version(firmware, version)
        filesystems, shares = parse_volumes(volumes, degraded_volumes(states))
        return DeviceData(
            kind=self.kind,
            name=name or model or "QNAP",
            host=self.host,
            manufacturer="QNAP",
            model=model,
            firmware=version,
            serial_number=_get(system, "serial_number"),
            mac=self._own_mac(system),
            disks=parse_disks(drives),
            filesystems=filesystems,
            shares=shares,
            system_update={
                "title": f"QNAP {latest}",
                "installed": version or "",
                "latest": latest,
            }
            if latest
            else None,
            # Older versions only show the system to administrators.
            excess_privileges=["administrator"]
            if admin and _numbers(version) >= ROLES_SINCE
            else [],
        )

    def _own_mac(self, system: ET.Element) -> str | None:
        """The MAC of the port with the address HomeCMDB used."""
        for number in range(1, (to_int(_get(system, "nic_cnt")) or 0) + 1):
            if self.host and _get(system, f"eth_ip{number}") == self.host:
                return normalize_mac(_get(system, f"eth_mac{number}"))
        return None
