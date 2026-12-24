"""Unraid (7.2 and newer), read only, with an API key.

The GraphQL API that is part of Unraid since 7.2 (older versions: with the
Unraid Connect plugin). A key with the role *Viewer* is enough; a key that
can do more is reported.

Every part is a query of its own, so one that fails (Docker or VMs switched
off, a field that this version does not have) does not stop the rest.

The ``disks`` query and the temperature sensors are never used: they wake
drives that are asleep. The ``array`` query does not. That is why a drive's
health is its state in the array and not its SMART status.
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar
from urllib.parse import urljoin, urlparse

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
from .docker import parse_containers
from .nas import SlowCache, percent_used, text, to_int

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_API_KEY = "api_key"
TIMEOUT = aiohttp.ClientTimeout(total=30)
#: Host of Unraid's own certificates, where https addresses redirect to.
CERTIFICATE_DOMAIN = ".myunraid.net"

QUERY_INFO = """query {
  info {
    system { manufacturer model serial }
    baseboard { manufacturer model serial }
    os { hostname }
    versions { core { unraid } }
  }
}"""
_DRIVE = "id name device size status rotational"
_FS = "fsSize fsUsed fsFree fsType"
QUERY_ARRAY = f"""query {{
  array {{
    state
    capacity {{ kilobytes {{ free used total }} }}
    boot {{ id name device size status {_FS} }}
    parities {{ {_DRIVE} }}
    disks {{ {_DRIVE} }}
    caches {{ {_DRIVE} {_FS} }}
  }}
}}"""
QUERY_SHARES = "query { shares { name comment } }"
QUERY_VMS = "query { vms { domains { id name state } } }"
_CONTAINER = (
    "names image imageId state labels networkSettings"
    " ports { publicPort } hostConfig { networkMode }"
)
QUERY_CONTAINERS = f"query {{ docker {{ containers {{ {_CONTAINER} }} }} }}"
QUERY_CONTAINER_UPDATES = "query { docker { containers { names isUpdateAvailable } } }"
QUERY_INTERFACES = "query { networkInterfaces { ipAddress macAddress } }"
QUERY_RIGHTS = "query { me { roles permissions { resource actions } } }"
QUERY_ROLES = "query { me { roles } }"

GUEST_STATES = {
    "RUNNING": "running",
    "IDLE": "running",
    "SHUTDOWN": "running",  # shutting down, not off yet
    "PAUSED": "paused",
    "PMSUSPENDED": "suspended",
    "SHUTOFF": "stopped",
    "CRASHED": "stopped",
}
#: State of a drive in the array -> what is wrong with it.
BAD_DRIVES = {
    "DISK_DSBL": "DISABLED",
    "DISK_DSBL_NEW": "DISABLED",
    "DISK_NP_DSBL": "MISSING",
    "DISK_NP_MISSING": "MISSING",
    "DISK_INVALID": "INVALID",
    "DISK_WRONG": "WRONG DRIVE",
}
#: No drive in this slot.
EMPTY_SLOT = "DISK_NP"
#: States of the array that are somebody's choice, not a fault.
ARRAY_FINE = frozenset({"STARTED", "STOPPED", "NEW_ARRAY", "NO_DATA_DISKS"})
READ_ONLY_ROLES = frozenset({"VIEWER", "GUEST"})
#: Names that mainboard makers forgot to fill in.
_NO_NAME = re.compile(
    r"o\.?e\.?m\b|default|not (?:specified|available)|none|unknown"
    r"|system (?:serial|product|manufacturer)|^0*$|123456",
    re.IGNORECASE,
)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> list[dict[str, Any]]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _known(value: Any) -> str | None:
    """Text, unless it is a mainboard maker's placeholder."""
    value = text(value)
    return None if value is None or _NO_NAME.search(value) else value


def _bytes(kilobytes: Any) -> int | None:
    value = to_int(kilobytes)
    return value * 1024 if value is not None else None


def _local_id(value: Any) -> str | None:
    """The id without the server's id in front ("<server>:<id>")."""
    value = text(value)
    return value.rsplit(":", 1)[-1] or None if value else None


def split_drive_id(value: Any) -> tuple[str | None, str | None]:
    """ "WDC_WD40EFRX-68N32N0_WD-WCC7K1234567" -> (model, serial number)."""
    name = _local_id(value)
    if not name:
        return None, None
    model, _, serial = name.rpartition("_")
    if model and len(serial) >= 6 and any(c.isdigit() for c in serial):
        return model.replace("_", " "), serial
    return name.replace("_", " "), None


def drive_health(status: Any) -> str | None:
    """GOOD, None (not known) or what is wrong."""
    status = str(status or "").upper()
    return "GOOD" if status == "DISK_OK" else BAD_DRIVES.get(status)


def parse_disks(array: dict[str, Any]) -> list[dict[str, Any]]:
    """Parity, data and pool drives and the boot device."""
    boot = _dict(array.get("boot"))
    drives = [
        *_rows(array.get("parities")),
        *_rows(array.get("disks")),
        *_rows(array.get("caches")),
        *([boot] if boot else []),
    ]
    result = []
    for drive in drives:
        device = text(drive.get("device"))
        if not device or drive.get("status") == EMPTY_SLOT:
            continue
        model, serial = split_drive_id(drive.get("id"))
        rotational = drive.get("rotational")
        disk = {
            "device": device,
            "model": model,
            "vendor": None,
            "serial": serial,
            "size": _bytes(drive.get("size")),
            "smart": drive_health(drive.get("status")),
            "type": None if rotational is None else "HDD" if rotational else "SSD",
        }
        if drive is boot:
            disk["system_disk"] = True
        result.append(disk)
    return result


def _array_health(array: dict[str, Any]) -> str | None:
    """What is wrong with the array as a whole."""
    drives = [*_rows(array.get("parities")), *_rows(array.get("disks"))]
    bad = [
        f"{text(d.get('name')) or 'disk'} {BAD_DRIVES[d['status']].lower()}"
        for d in drives
        if d.get("status") in BAD_DRIVES
    ]
    if bad:
        return ", ".join(bad)
    state = text(array.get("state"))
    if state and state not in ARRAY_FINE:
        return state.replace("_", " ").lower()
    return None


def parse_filesystems(array: dict[str, Any]) -> list[dict[str, Any]]:
    """The array as a whole, each pool and the boot device.

    Not each data drive: Unraid fills those one by one, so a full one is
    normal as long as the array has space.
    """
    result = []
    data = [d for d in _rows(array.get("disks")) if d.get("status") != EMPTY_SLOT]
    parity = [d for d in _rows(array.get("parities")) if d.get("status") != EMPTY_SLOT]
    if data:
        capacity = _dict(_dict(array.get("capacity")).get("kilobytes"))
        size, used = _bytes(capacity.get("total")), _bytes(capacity.get("used"))
        result.append(
            {
                "label": "Array",
                "device": "array",
                "type": "unraid",
                "mountpoint": "/mnt/user",
                "size": size or None,
                "available": _bytes(capacity.get("free")) if size else None,
                "used_percent": percent_used(size, used),
                "raid": f"{len(data)} data, {len(parity)} parity",
                "health": _array_health(array),
            }
        )
    caches = _rows(array.get("caches"))
    names = {str(c.get("name")) for c in caches}
    boot = _dict(array.get("boot"))
    for drive in [*caches, *([boot] if boot else [])]:
        name, size = text(drive.get("name")), _bytes(drive.get("fsSize"))
        if not name or not size:  # a further drive of a pool
            continue
        # Drives of one pool: "cache", "cache2", "cache3".
        members = [n for n in names if re.fullmatch(rf"{re.escape(name)}\d*", n)]
        free, used = _bytes(drive.get("fsFree")), _bytes(drive.get("fsUsed"))
        if not used and free is not None:  # ZFS pools do not tell what is used
            used = max(size - free, 0)
        device = text(drive.get("device"))
        result.append(
            {
                "label": name,
                "device": name,
                "disk": device if len(members) <= 1 else None,
                "type": (text(drive.get("fsType")) or "").lower() or None,
                "mountpoint": "/boot" if drive is boot else f"/mnt/{name}",
                "size": size,
                "available": free,
                "used_percent": percent_used(size, used),
                "raid": f"{len(members)} drives" if len(members) > 1 else None,
                "health": next(
                    (
                        BAD_DRIVES[c["status"]].lower()
                        for c in caches
                        if c.get("name") in members and c.get("status") in BAD_DRIVES
                    ),
                    None,
                ),
            }
        )
    return result


def parse_shares(shares: Any) -> list[dict[str, Any]]:
    """User shares. The API does not tell how they are exported (SMB, NFS)."""
    return [
        {
            "name": name,
            "path": f"/mnt/user/{name}",
            "filesystem": None,
            "comment": text(row.get("comment")),
            "protocols": [],
        }
        for row in _rows(shares)
        if (name := text(row.get("name")))
    ]


def parse_vms(domains: Any, node: str) -> list[Guest]:
    """Virtual machines."""
    guests = []
    for row in _rows(domains):
        guest_id = _local_id(row.get("id"))
        if not guest_id:
            continue
        state = GUEST_STATES.get(str(row.get("state")).upper())
        guests.append(
            Guest(
                guest_id=f"vm-{guest_id}",
                name=text(row.get("name")) or guest_id,
                kind="vm",
                node=node,
                running=None if state is None else state == "running",
                state=state,
            )
        )
    return guests


def parse_docker(rows: Any, host: str) -> list[Container]:
    """Containers: the Docker Engine's own answer, with other key names."""
    return parse_containers(
        [
            {
                "Names": row.get("names"),
                "Image": row.get("image"),
                "ImageID": _image_id(row.get("imageId")),
                "State": (text(row.get("state")) or "").lower() or None,
                "Labels": _dict(row.get("labels")),
                "NetworkSettings": _dict(row.get("networkSettings")),
                "HostConfig": {
                    "NetworkMode": _dict(row.get("hostConfig")).get("networkMode")
                },
                "Ports": [
                    {"PublicPort": p.get("publicPort")} for p in _rows(row.get("ports"))
                ],
            }
            for row in _rows(rows)
        ],
        host,
    )


def _image_id(value: Any) -> str | None:
    """ "sha256:...", also when the server's id is in front of it."""
    _, found, digest = str(value or "").rpartition("sha256:")
    return f"sha256:{digest}" if found and digest else None


def parse_container_updates(
    rows: Any, containers: list[Container]
) -> list[dict[str, str]]:
    """Containers for which Unraid found a newer image."""
    tags = {c.name: c.tag for c in containers}
    updates = []
    for row in _rows(rows):
        names = row.get("names")
        name = str(names[0]).lstrip("/") if isinstance(names, list) and names else ""
        if name and row.get("isUpdateAvailable") is True:
            updates.append(
                {
                    "package": name,
                    "installed": tags.get(name) or "",
                    "latest": "new image",
                }
            )
    return updates


def excess_rights(me: Any) -> list[str]:
    """Roles and permissions of the key that go further than reading."""
    me = _dict(me)
    roles = me.get("roles")
    names = {str(r).upper() for r in roles} if isinstance(roles, list) else set()
    if "ADMIN" in names:
        return ["ADMIN"]
    excess = names - READ_ONLY_ROLES
    for row in _rows(me.get("permissions")):
        for action in row.get("actions") or []:
            # READ_ANY, or read:any in the first versions.
            if not str(action).upper().startswith("READ"):
                excess.add(f"{row.get('resource')}:{action}")
    return sorted(excess)


class UnraidAdapter(DeviceAdapter):
    """System, array, pools, shares, VMs and containers of an Unraid server."""

    adapter_type: ClassVar[str] = "unraid"
    name: ClassVar[str] = "Unraid"
    kind: ClassVar[str] = KIND_STORAGE

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Start at the configured address."""
        super().__init__(session, config)
        self._endpoint = f"{self.base_url}/graphql"
        self._slow = SlowCache()

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address and API key."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_API_KEY, default=defaults.get(CONF_API_KEY, "")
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

    def _redirect(self, location: str | None) -> str:
        """The address to follow, only where the key may go.

        Unraid sends http to https, and its own address to the name in its
        myunraid.net certificate.
        """
        target = urljoin(self._endpoint, location or "")
        old, new = urlparse(self._endpoint), urlparse(target)
        host = new.hostname or ""
        same = host == old.hostname and (
            new.scheme == "https" or new.scheme == old.scheme
        )
        if not location or not (
            same or (new.scheme == "https" and host.endswith(CERTIFICATE_DOMAIN))
        ):
            raise AdapterError(f"Unraid sends HomeCMDB to another address: {host}")
        if new.path.rstrip("/") != "/graphql":
            raise AdapterError(
                "No Unraid API at this address; it is part of Unraid 7.2 and newer"
            )
        return target

    async def _query(self, query: str) -> dict[str, Any]:
        """The data of one GraphQL query."""
        for _ in range(3):
            try:
                async with self.session.post(
                    self._endpoint,
                    json={"query": query},
                    headers={"x-api-key": str(self.config[CONF_API_KEY]).strip()},
                    timeout=TIMEOUT,
                    allow_redirects=False,
                ) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        self._endpoint = self._redirect(resp.headers.get("Location"))
                        continue
                    if resp.status in (401, 403):
                        raise AdapterAuthError("Unraid rejected the API key")
                    if resp.status in (404, 405):
                        raise AdapterError(
                            "No Unraid API at this address; it is part of Unraid"
                            " 7.2 and newer"
                        )
                    if resp.status == 429 or resp.status >= 500:
                        raise AdapterError(f"Unraid answered HTTP {resp.status}")
                    return self._data(await resp.json(content_type=None))
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                # The name in the certificate may have changed: start over.
                self._endpoint = f"{self.base_url}/graphql"
                raise AdapterError(
                    f"Cannot reach Unraid: {err or type(err).__name__}"
                ) from err
        raise AdapterError("Unraid keeps redirecting")

    @staticmethod
    def _data(answer: Any) -> dict[str, Any]:
        """The data; errors only count when nothing came back."""
        answer = _dict(answer)
        data = _dict(answer.get("data"))
        if any(value is not None for value in data.values()):
            return data
        errors = _rows(answer.get("errors"))
        message = "; ".join(str(e.get("message")) for e in errors[:3])
        codes = {str(_dict(e.get("extensions")).get("code")).upper() for e in errors}
        if codes & {"UNAUTHENTICATED", "UNAUTHORIZED"}:
            raise AdapterAuthError("Unraid rejected the API key")
        if "FORBIDDEN" in codes or "forbidden" in message.lower():
            raise AdapterAuthError(
                "This API key may not read the system; give it the role Viewer"
            )
        raise AdapterError(f"Unraid: {message or 'no usable answer'}")

    async def _optional(self, query: str) -> dict[str, Any]:
        """A query that may fail without stopping the rest."""
        try:
            return await self._query(query)
        except AdapterError as err:
            _LOGGER.debug("%s", err)
            return {}

    async def async_get_data(self) -> DeviceData:
        """All parts, in the vendor-neutral shape."""
        info = _dict((await self._query(QUERY_INFO)).get("info"))
        version = text(_dict(_dict(info.get("versions")).get("core")).get("unraid"))
        if not version:
            raise AdapterError("This does not look like an Unraid server")
        array = _dict((await self._query(QUERY_ARRAY)).get("array"))
        shares = (await self._optional(QUERY_SHARES)).get("shares")
        vms = _dict((await self._optional(QUERY_VMS)).get("vms"))
        docker = _dict((await self._optional(QUERY_CONTAINERS)).get("docker"))
        containers = parse_docker(docker.get("containers"), "nas")
        newer: dict[str, Any] = {}
        if containers:
            newer = _dict((await self._optional(QUERY_CONTAINER_UPDATES)).get("docker"))
        me = (await self._optional(QUERY_RIGHTS)).get("me")
        if me is None:
            me = (await self._optional(QUERY_ROLES)).get("me")

        name = text(_dict(info.get("os")).get("hostname")) or self.host or "Unraid"
        name = name if name == self.host else name.split(".")[0]
        # A self-built server often only has the name of its mainboard.
        machine = next(
            (
                part
                for key in ("system", "baseboard")
                if _known((part := _dict(info.get(key))).get("model"))
            ),
            {},
        )
        return DeviceData(
            kind=self.kind,
            name=name,
            host=self.host,
            manufacturer=_known(machine.get("manufacturer")) or "Unraid",
            model=_known(machine.get("model")) or "Unraid server",
            firmware=version,
            serial_number=_known(machine.get("serial")),
            mac=await self._slow.get("mac", self._own_mac),
            disks=parse_disks(array),
            filesystems=parse_filesystems(array),
            shares=parse_shares(shares),
            updates=parse_container_updates(newer.get("containers"), containers),
            guests=parse_vms(vms.get("domains"), name),
            docker_hosts=[
                DockerHost(key="nas", name=name, address=self.host, online=True)
            ]
            if containers
            else [],
            containers=containers,
            excess_privileges=excess_rights(me),
        )

    async def _own_mac(self) -> str | None:
        """The MAC of the interface with the address HomeCMDB used.

        Rarely asked: the server scans all its interfaces for it.
        """
        rows = (await self._optional(QUERY_INTERFACES)).get("networkInterfaces")
        return next(
            (
                normalize_mac(row.get("macAddress"))
                for row in _rows(rows)
                if self.host and row.get("ipAddress") == self.host
            ),
            None,
        )
