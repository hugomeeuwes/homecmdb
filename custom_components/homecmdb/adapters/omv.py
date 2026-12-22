"""openmediavault connection (JSON-RPC of the web interface), read only.

Reads the system (version, pending package updates), the disks with their
SMART health and the file systems with how full they are. openmediavault
has no read-only administrator; the disk and SMART calls need the admin
account. HomeCMDB only calls read methods and logs out after each read.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol
from homeassistant.helpers import selector

from .base import CONF_VERIFY_SSL, AdapterAuthError, AdapterError
from .devices import KIND_STORAGE, DeviceAdapter, DeviceData

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
TIMEOUT = aiohttp.ClientTimeout(total=30)
ALL = {"start": 0, "limit": -1}


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rows(result: Any) -> list[dict[str, Any]]:
    """A list result, or the "data" of a paged one."""
    if isinstance(result, dict):
        result = result.get("data")
    return [r for r in result or [] if isinstance(r, dict)]


#: Disks of a virtual machine (no SMART of their own).
_VIRTUAL_DISK = ("qemu", "virtio", "vmware", "vbox", "virtual disk", "xen")


def _is_virtual(disk: dict[str, Any]) -> bool:
    text = " ".join(
        str(disk.get(k) or "") for k in ("vendor", "model", "devicefile")
    ).lower()
    return any(word in text for word in _VIRTUAL_DISK)


def parse_disks(
    disks: list[dict[str, Any]], smart: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Disks with their SMART assessment (None = no SMART, e.g. virtual)."""
    health: dict[str, str | None] = {}
    for row in smart:
        status = row.get("overallstatus")
        # When openmediavault cannot read SMART at all it still reports
        # BAD_STATUS, without a temperature: that is "unknown", not bad.
        if status == "BAD_STATUS" and row.get("temperature") in ("", None):
            status = "UNKNOWN"
        for key in ("devicefile", "canonicaldevicefile"):
            if row.get(key):
                health[str(row[key])] = status
    result = []
    for disk in disks:
        device = str(disk.get("devicefile") or disk.get("canonicaldevicefile") or "")
        if not device:
            continue
        smart_status = health.get(device) or health.get(
            str(disk.get("canonicaldevicefile"))
        )
        if _is_virtual(disk):
            smart_status = None  # virtual disks have no real SMART data
        result.append(
            {
                "device": disk.get("devicename") or device.rsplit("/", 1)[-1],
                "model": str(disk.get("model") or "").strip() or None,
                "vendor": str(disk.get("vendor") or "").strip() or None,
                "serial": str(disk.get("serialnumber") or "").strip() or None,
                "size": _int(disk.get("size")),
                "smart": smart_status,
                "system_disk": bool(disk.get("isroot")),
            }
        )
    return result


def _basename(path: Any) -> str | None:
    """ "/dev/sda1" -> "sda1"."""
    return str(path).rsplit("/", 1)[-1] or None if path else None


def parse_filesystems(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mounted file systems with size and how full they are (percent)."""
    result = []
    for row in rows:
        if not row.get("mounted"):
            continue
        percent = _int(row.get("percentage"))
        result.append(
            {
                "label": row.get("label") or row.get("devicename") or None,
                "device": _basename(
                    row.get("canonicaldevicefile")
                    or row.get("devicename")
                    or row.get("devicefile")
                ),
                "disk": _basename(row.get("parentdevicefile")),
                "type": row.get("type") or None,
                "mountpoint": row.get("mountpoint") or None,
                "size": _int(row.get("size")),
                "available": _int(row.get("available")),
                "used_percent": percent
                if percent is not None and percent >= 0
                else None,
            }
        )
    return result


def parse_shares(
    folders: list[dict[str, Any]],
    smb: list[dict[str, Any]],
    nfs: list[dict[str, Any]],
    filesystems: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Shared folders with how they are shared (SMB, NFS) and where."""
    labels = {
        fs.get("mountpoint"): fs.get("label")
        for fs in filesystems
        if fs.get("mountpoint")
    }
    shares: dict[str, dict[str, Any]] = {}
    for folder in folders:
        name = str(folder.get("name") or "")
        if not name:
            continue
        mountpoint = str(folder.get("mountpoint") or "")
        parts = [p.strip("/") for p in (mountpoint, folder.get("reldirpath")) if p]
        shares[str(folder.get("uuid") or name)] = {
            "name": name,
            "path": "/" + "/".join(p for p in parts if p) if parts else None,
            "filesystem": labels.get(mountpoint) or mountpoint or None,
            "comment": folder.get("comment") or None,
            "protocols": [],
        }
    for row in smb:
        share = shares.get(str(row.get("sharedfolderref")))
        if share is None or not row.get("enable", True):
            continue
        share["protocols"].append("SMB")
        share["guest"] = row.get("guest") not in (None, "no", False, 0)
        share["read_only"] = bool(row.get("readonly"))
    for row in nfs:
        share = shares.get(str(row.get("sharedfolderref")))
        if share is None:
            continue
        if "NFS" not in share["protocols"]:
            share["protocols"].append("NFS")
        clients = share.setdefault("nfs_clients", [])
        if row.get("client"):
            clients.append(str(row["client"]))
    return list(shares.values())


class OmvAdapter(DeviceAdapter):
    """System, disks, SMART and file systems of an openmediavault NAS."""

    adapter_type: ClassVar[str] = "omv"
    name: ClassVar[str] = "openmediavault"
    kind: ClassVar[str] = KIND_STORAGE

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, admin user and password."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "admin")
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
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        return url if "://" in url else f"http://{url}"

    async def _call(
        self, cookies: dict[str, str], service: str, method: str, params: Any = None
    ) -> Any:
        headers = {"Content-Type": "application/json"}
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        try:
            async with self.session.post(
                f"{self.base_url}/rpc.php",
                json={"service": service, "method": method, "params": params},
                headers=headers,
                timeout=TIMEOUT,
            ) as resp:
                # Kept here, not in HA's shared cookie jar (which ignores
                # cookies from an IP address).
                cookies.update({k: m.value for k, m in resp.cookies.items()})
                if resp.status == 401:
                    raise AdapterAuthError("openmediavault: session not valid")
                if resp.status >= 400 and resp.status != 500:
                    raise AdapterError(f"openmediavault answered HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(f"Cannot reach openmediavault: {err}") from err
        error = (body or {}).get("error") if isinstance(body, dict) else None
        if error:
            message = str(error.get("message") or error)
            if service == "Session":
                raise AdapterAuthError(f"openmediavault: {message}")
            raise AdapterError(f"openmediavault {service}.{method}: {message}")
        return body.get("response") if isinstance(body, dict) else None

    async def _optional(
        self, cookies: dict[str, str], service: str, method: str, params: Any = None
    ) -> Any:
        """A call that may fail (plugin missing, no rights) without stopping."""
        try:
            return await self._call(cookies, service, method, params)
        except AdapterAuthError:
            raise
        except AdapterError as err:
            _LOGGER.debug("%s", err)
            return None

    async def async_get_data(self) -> DeviceData:
        """Log in, read system, disks, SMART and file systems, log out."""
        cookies: dict[str, str] = {}
        result = await self._call(
            cookies,
            "Session",
            "login",
            {
                "username": str(self.config.get(CONF_USERNAME) or ""),
                "password": str(self.config.get(CONF_PASSWORD) or ""),
            },
        )
        if isinstance(result, dict) and result.get("authenticated") is False:
            raise AdapterAuthError("openmediavault rejected the login")
        try:
            info = await self._call(cookies, "System", "getInformation") or {}
            if "version" not in info:
                raise AdapterAuthError(
                    "This openmediavault user is not an administrator"
                )
            disks = _rows(await self._optional(cookies, "DiskMgmt", "enumerateDevices"))
            smart = _rows(await self._optional(cookies, "Smart", "getList", ALL))
            filesystems = _rows(
                await self._optional(cookies, "FileSystemMgmt", "enumerateFilesystems")
            )
            upgrades = _rows(await self._optional(cookies, "Apt", "enumerateUpgraded"))
            folders = _rows(await self._optional(cookies, "ShareMgmt", "getList", ALL))
            smb = _rows(await self._optional(cookies, "SMB", "getShareList", ALL))
            nfs = _rows(await self._optional(cookies, "NFS", "getShareList", ALL))
        finally:
            try:
                await self._call(cookies, "Session", "logout")
            except AdapterError:
                pass
        version = str(info.get("version") or "").split(" ")[0] or None
        updates = [
            {
                "package": str(p.get("name") or p.get("package")),
                "installed": str(p.get("oldversion") or ""),
                "latest": str(p.get("version") or ""),
            }
            for p in upgrades
            if p.get("name") or p.get("package")
        ]
        if not updates and _int(info.get("availablePkgUpdates")):
            updates = [{"package": "?", "installed": "", "latest": ""}] * int(
                info["availablePkgUpdates"]
            )
        hostname = str(info.get("hostname") or "").split(".")[0]
        return DeviceData(
            kind=self.kind,
            name=hostname or self.host or "openmediavault",
            host=self.host,
            manufacturer="openmediavault",
            model="openmediavault",
            firmware=version,
            disks=parse_disks(disks, smart),
            filesystems=parse_filesystems(filesystems),
            shares=parse_shares(folders, smb, nfs, parse_filesystems(filesystems)),
            updates=updates,
        )
