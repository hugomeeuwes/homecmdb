"""Synology NAS (DSM 6 and 7) over the DSM Web API, read only.

Synology documents the login, File Station and Virtual Machine Manager
APIs. Storage, shared folders, packages and Container Manager use the API
of DSM's own web interface, the same one Home Assistant's Synology DSM
integration uses; what a NAS does not have (an older DSM, no Virtual
Machine Manager) is skipped.

Storage information is only given to members of the administrators group.
Such an account can be denied every application and shared folder and still
read it, so that is what HomeCMDB asks for; an account that can open files
is reported. HomeCMDB only calls read methods and logs out after each read.
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

import aiohttp
import voluptuous as vol
from homeassistant.helpers import selector

from .base import CONF_VERIFY_SSL, AdapterAuthError, AdapterError, normalize_mac
from .devices import (
    KIND_STORAGE,
    Container,
    DeviceAdapter,
    DeviceData,
    DockerHost,
    Guest,
)
from .docker import PROJECT_LABELS, VERSION_LABELS, split_image
from .nas import (
    SlowCache,
    disk_health,
    is_virtual_disk,
    percent_used,
    pool_health,
    text,
    to_int,
    version_key,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
TIMEOUT = aiohttp.ClientTimeout(total=30)

API_AUTH = "SYNO.API.Auth"
API_INFO = "SYNO.DSM.Info"
API_NETWORK = "SYNO.DSM.Network"
API_STORAGE = "SYNO.Storage.CGI.Storage"
API_SHARE = "SYNO.Core.Share"
API_UPGRADE = "SYNO.Core.Upgrade.Server"
API_PACKAGE = "SYNO.Core.Package"
API_CATALOGUE = "SYNO.Core.Package.Server"
API_GUEST = "SYNO.Virtualization.API.Guest"
API_CONTAINER = "SYNO.Docker.Container"
API_FILES = "SYNO.FileStation.List"

#: API -> newest version HomeCMDB knows the answer of (None: any).
APIS: dict[str, int | None] = {
    API_AUTH: 6,
    API_INFO: None,
    API_NETWORK: None,
    API_STORAGE: 1,
    API_SHARE: 1,
    API_UPGRADE: None,
    API_PACKAGE: 2,
    API_CATALOGUE: 2,
    API_GUEST: 1,
    API_CONTAINER: 1,
    API_FILES: 2,
}
#: "Insufficient privilege", of the user and of the application.
NO_RIGHTS = (105, 160)
#: Refused logins, with what to do about them.
LOGIN_ERRORS = {
    400: "wrong user name or password",
    401: "the account is disabled",
    402: "the account may not log in",
    403: "the account needs a 2-step verification code; use a separate account"
    " that is exempt from 2-step verification",
    404: "the 2-step verification code was not accepted",
    406: "2-step verification is enforced for this account; use a separate"
    " account that is exempt from it",
    407: "DSM blocked this address after too many failed logins",
    408: "the password has expired",
    409: "the password has expired",
    410: "the password must be changed first",
    411: "the account is locked",
}
#: Virtual Machine Manager status -> run state (others: not known).
GUEST_STATES = {
    "running": "running",
    "shutting_down": "running",
    "booting": "running",
    "shutdown": "stopped",
    "crashed": "dead",
    "ha_standby": "stopped",
}
#: The package that contains Docker (DSM 7.2, before).
DOCKER_PACKAGES = ("ContainerManager", "Docker")


class SynologyError(AdapterError):
    """An error code of the DSM API."""

    def __init__(self, api: str, code: int | None) -> None:
        """Keep the code."""
        super().__init__(f"Synology {api}: error {code}")
        self.code = code


def _rows(data: Any, key: str) -> list[dict[str, Any]]:
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def parse_disks(data: Any) -> list[dict[str, Any]]:
    """Drives with their health and, for SSDs, the life left."""
    result = []
    for disk in _rows(data, "disks"):
        device = (
            text(disk.get("id")) or (text(disk.get("device")) or "").rsplit("/", 1)[-1]
        )
        if not device:
            continue
        life = disk.get("remain_life")
        if isinstance(life, dict):
            life = life.get("value")
        life = to_int(life)
        smart = disk_health(disk.get("smart_status"))
        # DSM's own warnings count too, also when SMART itself is fine.
        if smart in (None, "GOOD"):
            if disk.get("exceed_bad_sector_thr") is True:
                smart = "BAD_SECTORS"
            elif disk.get("below_remain_life_thr") is True:
                smart = "LIFE_LEFT_LOW"
        vendor, model = text(disk.get("vendor")), text(disk.get("model"))
        if is_virtual_disk(vendor, model):
            smart = life = None
        result.append(
            {
                "device": device,
                "model": model,
                "vendor": vendor,
                "serial": text(disk.get("serial")),
                "size": to_int(disk.get("size_total")),
                "smart": smart,
                "wearout": life if life is not None and 0 <= life <= 100 else None,
                "type": text(disk.get("diskType")),
            }
        )
    return result


def parse_volumes(data: Any) -> list[dict[str, Any]]:
    """Volumes with how full they are, and the drive when it is only one."""
    pools: dict[str, list[Any]] = {}
    for pool in _rows(data, "storagePools"):
        drives = pool.get("disks")
        for key in ("id", "pool_path"):
            if pool.get(key) and isinstance(drives, list):
                pools[str(pool[key])] = drives
    result = []
    for volume in _rows(data, "volumes"):
        name = text(volume.get("id"))
        path = text(volume.get("vol_path"))
        if not (name or path):
            continue
        size = volume.get("size")
        size = size if isinstance(size, dict) else {}
        total, used = to_int(size.get("total")), to_int(size.get("used"))
        drives = pools.get(str(volume.get("pool_path")), [])
        result.append(
            {
                "label": text(volume.get("vol_desc")) or name or path,
                "device": name,
                "disk": str(drives[0]) if len(drives) == 1 else None,
                "type": text(volume.get("fs_type")),
                "mountpoint": path or f"/{str(name).replace('_', '')}",
                "size": total,
                "available": total - used
                if total is not None and used is not None
                else None,
                "used_percent": percent_used(total, used),
                "raid": text(volume.get("device_type")),
                "health": pool_health(volume.get("status")),
            }
        )
    return result


def parse_shares(data: Any, volumes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shared folders and the volume they are on."""
    labels = {v["mountpoint"]: v["label"] for v in volumes}
    result = []
    for share in _rows(data, "shares"):
        name = text(share.get("name"))
        if not name:
            continue
        volume = text(share.get("vol_path"))
        result.append(
            {
                "name": name,
                "path": f"{volume}/{name}" if volume else None,
                "filesystem": labels.get(volume) or volume,
                "comment": text(share.get("desc")),
                "protocols": [],
            }
        )
    return result


def parse_guests(data: Any, node: str) -> list[Guest]:
    """Virtual machines of Virtual Machine Manager."""
    result = []
    for guest in _rows(data, "guests"):
        guest_id = text(guest.get("guest_id"))
        name = text(guest.get("guest_name")) or text(guest.get("name"))
        if not guest_id or not name:
            continue
        state = GUEST_STATES.get(str(guest.get("status")).lower())
        result.append(
            Guest(
                guest_id=guest_id,
                name=name,
                kind="vm",
                node=node,
                running=None if state is None else state == "running",
                state=state,
                macs=[
                    mac
                    for nic in _rows(guest, "vnics")
                    if (mac := normalize_mac(nic.get("mac")))
                ],
            )
        )
    return result


def parse_containers(data: Any, host: str) -> list[Container]:
    """Containers of Container Manager (or the older Docker package)."""
    result = []
    for row in _rows(data, "containers"):
        name = (text(row.get("name")) or "").lstrip("/")
        if not name:
            continue
        labels = row.get("Labels")
        labels = labels if isinstance(labels, dict) else {}
        image, tag = split_image(text(row.get("image")))
        version = next((labels[k] for k in VERSION_LABELS if labels.get(k)), None)
        if tag and tag != "latest":
            version = version or tag
        state = row.get("State")
        status = text(state.get("Status")) if isinstance(state, dict) else None
        status = status or text(row.get("status"))
        network = row.get("NetworkSettings")
        ports = network.get("Ports") if isinstance(network, dict) else None
        published = {
            port
            for bindings in (ports.values() if isinstance(ports, dict) else ())
            for binding in bindings or []
            if isinstance(binding, dict) and (port := to_int(binding.get("HostPort")))
        }
        result.append(
            Container(
                name=name,
                host=host,
                image=image,
                tag=tag,
                version=version,
                running=status.lower() == "running" if status else None,
                state=status.lower() if status else None,
                project=next(
                    (labels[k] for k in PROJECT_LABELS if labels.get(k)), None
                ),
                ports=sorted(published),
                image_ref=text(row.get("image")),
            )
        )
    return result


def parse_package_updates(
    installed: list[dict[str, Any]], catalogue: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """Installed packages with a newer version in Synology's catalogue."""
    latest = {p.get("id"): text(p.get("version")) for p in catalogue}
    result = []
    for package in installed:
        have, new = text(package.get("version")), latest.get(package.get("id"))
        if have and new and version_key(new) > version_key(have):
            result.append(
                {
                    "package": text(package.get("name")) or str(package.get("id")),
                    "installed": have,
                    "latest": new,
                }
            )
    return result


class SynologyAdapter(DeviceAdapter):
    """System, drives, volumes, shares, VMs and containers of a Synology."""

    adapter_type: ClassVar[str] = "synology"
    name: ClassVar[str] = "Synology DSM"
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
        """https on port 5001 unless the address says otherwise."""
        url = str(self.config[CONF_URL]).strip().rstrip("/")
        if "://" in url:
            return url
        host = url.rsplit("]", 1)[-1]  # after an IPv6 address
        return f"https://{url}" if ":" in host else f"https://{url}:5001"

    async def _request(
        self, path: str, params: dict[str, Any], *, post: bool = False
    ) -> Any:
        """One API call; returns ``data`` or raises ``SynologyError``."""
        kwargs = {"data": params} if post else {"params": params}
        try:
            async with self.session.request(
                "POST" if post else "GET",
                f"{self.base_url}/webapi/{path}",
                timeout=TIMEOUT,
                **kwargs,
            ) as resp:
                if resp.status >= 400:
                    raise AdapterError(f"Synology answered HTTP {resp.status}")
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(
                f"Cannot reach the Synology: {err or type(err).__name__}"
            ) from err
        if not isinstance(body, dict):
            raise AdapterError("This does not look like a Synology (DSM)")
        if not body.get("success"):
            error = body.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            raise SynologyError(str(params["api"]), to_int(code))
        return body.get("data")

    async def async_get_data(self) -> DeviceData:
        """Log in, read everything the NAS offers, log out."""
        apis = await self._request(
            "query.cgi",
            {
                "api": "SYNO.API.Info",
                "version": 1,
                "method": "query",
                "query": ",".join(APIS),
            },
        )
        if not isinstance(apis, dict) or API_AUTH not in apis:
            raise AdapterError("This does not look like a Synology (DSM)")
        sid: str | None = None

        async def call(
            api: str, method: str, *, post: bool = False, **params: Any
        ) -> Any:
            info = apis.get(api)
            if not isinstance(info, dict):
                raise SynologyError(api, 102)  # not on this NAS
            version = to_int(info.get("maxVersion")) or 1
            if (known := APIS[api]) is not None:
                version = min(version, known)
            query = {"api": api, "version": version, "method": method, **params}
            if sid:
                query["_sid"] = sid
            return await self._request(
                str(info.get("path") or "entry.cgi"), query, post=post
            )

        async def optional(api: str, method: str, **params: Any) -> Any:
            """A call that may fail (package missing) without stopping."""
            if api not in apis:
                return None
            try:
                return await call(api, method, **params)
            except AdapterError as err:
                _LOGGER.debug("%s", err)
                return None

        try:
            login = await call(
                API_AUTH,
                "login",
                post=True,  # keeps the password out of the NAS's web log
                account=str(self.config.get(CONF_USERNAME) or ""),
                passwd=str(self.config.get(CONF_PASSWORD) or ""),
                format="sid",
            )
        except SynologyError as err:
            reason = LOGIN_ERRORS.get(err.code or 0, f"error {err.code}")
            raise AdapterAuthError(f"Synology refused the login: {reason}") from err
        sid = text(login.get("sid")) if isinstance(login, dict) else None
        if not sid:
            raise AdapterAuthError("Synology gave no session")
        try:
            try:
                storage = await call(API_STORAGE, "load_info")
            except SynologyError as err:
                if err.code in NO_RIGHTS:
                    raise AdapterAuthError(
                        "This Synology account is not a member of the"
                        " administrators group, so DSM does not show storage"
                    ) from err
                raise
            info = await optional(API_INFO, "getinfo")
            network = await optional(API_NETWORK, "list")
            shares = await optional(API_SHARE, "list", shareType="all")
            packages = _rows(await optional(API_PACKAGE, "list"), "packages")
            guests = await optional(API_GUEST, "list")
            containers = await optional(
                API_CONTAINER, "list", limit=-1, offset=0, type="all"
            )
            upgrade = await self._slow.get(
                "upgrade", lambda: optional(API_UPGRADE, "check")
            )
            catalogue = await self._slow.get(
                "catalogue",
                lambda: optional(
                    API_CATALOGUE, "list", blforcereload="false", blloadothers="false"
                ),
            )
            files = await self._slow.get(
                "files", lambda: optional(API_FILES, "list_share", limit=1)
            )
        finally:
            try:
                await call(API_AUTH, "logout")
            except AdapterError:
                pass
        return self._build(
            storage,
            info if isinstance(info, dict) else {},
            network if isinstance(network, dict) else {},
            shares,
            packages,
            guests,
            containers,
            upgrade,
            catalogue,
            files,
        )

    def _build(
        self,
        storage: Any,
        info: dict[str, Any],
        network: dict[str, Any],
        shares: Any,
        packages: list[dict[str, Any]],
        guests: Any,
        containers: Any,
        upgrade: Any,
        catalogue: Any,
        files: Any,
    ) -> DeviceData:
        """The vendor-neutral result of one read."""
        hostname = text(network.get("hostname"))
        name = hostname or text(info.get("model")) or self.host or "Synology"
        version = (text(info.get("version_string")) or "").removeprefix("DSM ")
        volumes = parse_volumes(storage)
        result = DeviceData(
            kind=self.kind,
            name=name,
            host=self.host,
            manufacturer="Synology",
            model=text(info.get("model")),
            firmware=version or None,
            serial_number=text(info.get("serial")),
            mac=self._own_mac(network),
            disks=parse_disks(storage),
            filesystems=volumes,
            shares=parse_shares(shares, volumes),
            updates=parse_package_updates(packages, _rows(catalogue, "packages")),
            guests=parse_guests(guests, name),
        )
        update = upgrade.get("update", upgrade) if isinstance(upgrade, dict) else {}
        latest = text(update.get("version")) if isinstance(update, dict) else None
        if latest and update.get("available") is True:
            latest = latest.removeprefix("DSM ")
            # Remembered for a while: may have been installed meanwhile.
            if latest != version:
                result.system_update = {
                    "title": f"DSM {latest}",
                    "installed": version,
                    "latest": latest,
                }
        if isinstance(containers, dict):
            engine = next((p for p in packages if p.get("id") in DOCKER_PACKAGES), {})
            result.docker_hosts = [
                DockerHost(
                    key="nas",
                    name=name,
                    address=self.host,
                    engine_version=text(engine.get("version")),
                    online=True,
                )
            ]
            result.containers = parse_containers(containers, "nas")
        if _rows(files, "shares"):
            result.excess_privileges = ["File Station (open files on the NAS)"]
        return result

    def _own_mac(self, network: dict[str, Any]) -> str | None:
        """The MAC of the interface with the address HomeCMDB used."""
        for nic in _rows(network, "interfaces"):
            addresses = {ip.get("address") for ip in _rows(nic, "ip")}
            if self.host in addresses:
                return normalize_mac(nic.get("mac"))
        return None
