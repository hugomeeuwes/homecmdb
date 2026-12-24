"""TrueNAS (SCALE / Community Edition and CORE), read only, with an API key.

* **TrueNAS 25.04 and newer**: the versioned JSON-RPC 2.0 API over a
  WebSocket (``wss://<host>/api/current``). A key of a user with the role
  *Readonly Admin* is enough; a key that can do more is reported.
* **TrueNAS CORE and SCALE up to 24.10**: the REST API (``/api/v2.0``).
  Its keys always have full rights. The REST API is gone from TrueNAS 26,
  and 25.10 raises an alert when it is used, so it is only tried when the
  WebSocket API does not exist.

Only https: TrueNAS revokes a key that is sent over plain http.

Parts that a version does not have (SMART test results since 25.10, apps on
CORE, jails on SCALE) are skipped.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Iterator
from typing import Any, ClassVar, Protocol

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
from .docker import split_image
from .nas import (
    SlowCache,
    is_virtual_disk,
    percent_used,
    pool_health,
    text,
    to_int,
)

_LOGGER = logging.getLogger(__name__)

CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_USERNAME = "username"
TIMEOUT = 30
#: A NAS with many datasets and apps gives large answers.
MAX_MESSAGE = 32 * 1024 * 1024
METHOD_NOT_FOUND = -32601

#: Method -> path of the same call in the REST API.
REST_PATHS = {
    "system.info": "system/info",
    "disk.query": "disk",
    "pool.query": "pool",
    "pool.dataset.query": "pool/dataset",
    "boot.get_state": "boot/get_state",
    "sharing.smb.query": "sharing/smb",
    "sharing.nfs.query": "sharing/nfs",
    "smart.test.results": "smart/test/results",
    "alert.list": "alert/list",
    "interface.query": "interface",
    "vm.query": "vm",
    "app.query": "app",
    "jail.query": "jail",
    "update.check_available": "update/check_available",
}
#: Reads that the REST API offers as POST.
REST_POST = frozenset({"update.check_available"})

GUEST_STATES = {
    "running": "running",
    "up": "running",
    "stopped": "stopped",
    "down": "stopped",
    "suspended": "suspended",
    "paused": "paused",
}
#: Serial numbers that mainboard makers forgot to fill in.
_NO_SERIAL = re.compile(
    r"o\.?e\.?m|default|not specified|none|unknown|^0*$|123456", re.IGNORECASE
)


class MethodMissingError(AdapterError):
    """This version of TrueNAS does not have the method."""


class NotAuthorizedError(AdapterError):
    """The key may not call the method."""


class _Api(Protocol):
    async def call(self, method: str, *params: Any) -> Any: ...


class WebSocketApi:
    """JSON-RPC 2.0 calls, one at a time, on an open WebSocket."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Use an open connection."""
        self._ws = ws
        self._id = 0

    async def call(self, method: str, *params: Any) -> Any:
        """The result of one call; events in between are skipped."""
        self._id += 1
        try:
            async with asyncio.timeout(TIMEOUT):
                await self._ws.send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": self._id,
                        "method": method,
                        "params": list(params),
                    }
                )
                while True:
                    message = await self._ws.receive()
                    if message.type is not aiohttp.WSMsgType.TEXT:
                        raise AdapterError("TrueNAS closed the connection")
                    answer = json.loads(message.data)
                    if isinstance(answer, dict) and answer.get("id") == self._id:
                        break
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
            raise AdapterError(
                f"No answer from TrueNAS ({method}): {err or type(err).__name__}"
            ) from err
        if error := answer.get("error"):
            raise _call_error(method, error)
        return answer.get("result")


def _call_error(method: str, error: Any) -> AdapterError:
    """The exception for a JSON-RPC error."""
    error = error if isinstance(error, dict) else {}
    data = error.get("data")
    data = data if isinstance(data, dict) else {}
    reason = text(data.get("reason")) or text(error.get("message")) or "error"
    if error.get("code") == METHOD_NOT_FOUND or data.get("errname") == "ENOMETHOD":
        return MethodMissingError(f"TrueNAS has no {method}")
    if data.get("errname") in ("EACCES", "EPERM", "ENOTAUTHENTICATED"):
        return NotAuthorizedError(f"TrueNAS {method}: {reason}")
    return AdapterError(f"TrueNAS {method}: {reason}")


class RestApi:
    """The same calls on the REST API of older versions."""

    def __init__(
        self, session: aiohttp.ClientSession, base_url: str, api_key: str
    ) -> None:
        """Keep what each request needs."""
        self._session = session
        self._url = f"{base_url}/api/v2.0"
        self._headers = {"Authorization": f"Bearer {api_key}"}

    async def call(self, method: str, *params: Any) -> Any:
        """The answer of one request (parameters are WebSocket only)."""
        path = REST_PATHS.get(method)
        if path is None:
            raise MethodMissingError(f"TrueNAS has no {method}")
        post = method in REST_POST
        kwargs: dict[str, Any] = {"json": {}} if post else {}
        try:
            async with self._session.request(
                "POST" if post else "GET",
                f"{self._url}/{path}",
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=TIMEOUT),
                **kwargs,
            ) as resp:
                if resp.status == 401:
                    raise AdapterAuthError("TrueNAS rejected the API key")
                if resp.status == 403:
                    raise NotAuthorizedError(f"TrueNAS {method}: not authorized")
                if resp.status in (404, 405):
                    raise MethodMissingError(f"TrueNAS has no {method}")
                if resp.status >= 400:
                    raise AdapterError(f"TrueNAS {method}: HTTP {resp.status}")
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise AdapterError(
                f"Cannot reach TrueNAS: {err or type(err).__name__}"
            ) from err


# --- Parsing ---------------------------------------------------------------


def _rows(value: Any) -> list[dict[str, Any]]:
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _parsed(value: Any) -> int | None:
    """The number of a ZFS property ({"parsed": ..., "rawvalue": ...})."""
    if isinstance(value, dict):
        value = value.get("parsed", value.get("rawvalue"))
    return to_int(value)


def _leaves(vdev: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """The drives of a vdev."""
    children = _rows(vdev.get("children"))
    if not children:
        yield vdev
    for child in children:
        yield from _leaves(child)


def zfs_drive_states(pools: list[dict[str, Any]]) -> dict[str, str]:
    """Drive name -> its state in a pool, only when that is bad."""
    bad: dict[str, str] = {}
    for pool in pools:
        for vdevs in _dict(pool.get("topology")).values():
            for vdev in _rows(vdevs):
                for leaf in _leaves(vdev):
                    state = pool_health(leaf.get("status"))
                    if state and leaf.get("disk"):
                        bad[str(leaf["disk"])] = state.upper()
    return bad


def smart_states(results: Any) -> dict[str, str]:
    """Drive name -> PASSED or FAILED, from its last finished SMART test."""
    states: dict[str, str] = {}
    for row in _rows(results):
        disk = text(row.get("disk"))
        for test in _rows(row.get("tests")):  # newest first
            status = str(test.get("status")).upper()
            if disk and status in ("SUCCESS", "FAILED"):
                states[disk] = "PASSED" if status == "SUCCESS" else "FAILED"
                break
    return states


def smart_alerts(alerts: Any) -> list[str]:
    """Texts of the active SMART alerts (all there is since 25.10)."""
    result = []
    for alert in _rows(alerts):
        if alert.get("dismissed") or alert.get("level") in ("INFO", "NOTICE"):
            continue
        if "smart" in f"{alert.get('klass')}{alert.get('source')}".lower():
            result.append(str(alert.get("formatted") or alert.get("text") or ""))
    return result


def parse_disks(
    disks: Any, pools: list[dict[str, Any]], tests: Any, alerts: Any
) -> list[dict[str, Any]]:
    """Drives; health from ZFS, then SMART alerts, then the last SMART test."""
    zfs, smart, warnings = (
        zfs_drive_states(pools),
        smart_states(tests),
        smart_alerts(alerts),
    )
    result = []
    for disk in _rows(disks):
        device = text(disk.get("name")) or text(disk.get("devname"))
        if not device:
            continue
        vendor, model = text(disk.get("vendor")), text(disk.get("model"))
        word = re.compile(rf"(?<![\w]){re.escape(device)}(?!\w)")
        health = zfs.get(device)
        if health is None and not is_virtual_disk(vendor, model):
            health = (
                "ALERT" if any(word.search(w) for w in warnings) else smart.get(device)
            )
        result.append(
            {
                "device": device,
                "model": model,
                "vendor": vendor,
                "serial": text(disk.get("serial")),
                "size": to_int(disk.get("size")),
                "smart": health,
                "type": text(disk.get("type")),
            }
        )
    return result


def _raid(topology: dict[str, Any]) -> str | None:
    """ "2x MIRROR", "RAIDZ1", "STRIPE"."""
    kinds = [str(v.get("type") or "DISK").upper() for v in _rows(topology.get("data"))]
    if not kinds:
        return None
    if set(kinds) == {"DISK"}:
        return "STRIPE" if len(kinds) > 1 else None
    counted = [(k, kinds.count(k)) for k in dict.fromkeys(kinds)]
    return ", ".join(f"{n}x {k}" if n > 1 else k for k, n in counted)


def parse_pools(
    pools: list[dict[str, Any]], datasets: Any, boot: Any
) -> list[dict[str, Any]]:
    """Pools as file systems.

    Used and available come from the pool's root dataset, like in the web
    interface: the size of the pool itself counts parity as space.
    """
    roots = {d.get("id"): d for d in _rows(datasets)}
    if isinstance(boot, dict) and boot.get("name"):
        pools = [*pools, boot]
    result = []
    for pool in pools:
        name = text(pool.get("name"))
        if not name:
            continue
        root = _dict(roots.get(name))
        used, free = _parsed(root.get("used")), _parsed(root.get("available"))
        if used is None or free is None:
            used, free = to_int(pool.get("allocated")), to_int(pool.get("free"))
        total = used + free if used is not None and free is not None else None
        topology = _dict(pool.get("topology"))
        drives = {
            leaf.get("disk")
            for vdev in _rows(topology.get("data"))
            for leaf in _leaves(vdev)
        } - {None}
        result.append(
            {
                "label": name,
                "device": name,
                "disk": str(drives.pop()) if len(drives) == 1 else None,
                "type": "zfs",
                "mountpoint": text(pool.get("path")) or name,
                "size": total,
                "available": free,
                "used_percent": percent_used(total, used),
                "raid": _raid(topology),
                "health": pool_health(pool.get("status")),
            }
        )
    return result


def parse_shares(
    smb: Any, nfs: Any, pools: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """SMB and NFS shares; both on one folder are one share."""

    def pool_of(path: str) -> str | None:
        return next(
            (p["label"] for p in pools if f"{path}/".startswith(f"{p['mountpoint']}/")),
            None,
        )

    shares: dict[str, dict[str, Any]] = {}
    for row in _rows(smb):
        name, path = text(row.get("name")), text(row.get("path"))
        if not name or not path or row.get("enabled") is False:
            continue
        shares[name] = {
            "name": name,
            "path": path,
            "filesystem": pool_of(path),
            "comment": text(row.get("comment")),
            "protocols": ["SMB"],
            "guest": bool(row.get("guestok")),
            "read_only": bool(row.get("ro") or row.get("readonly")),
        }
    for row in _rows(nfs):
        if row.get("enabled") is False:
            continue
        # CORE up to 12 has a list of paths, later versions one path.
        paths = [row["path"]] if row.get("path") else row.get("paths") or []
        clients = [str(c) for k in ("networks", "hosts") for c in row.get(k) or []]
        for path in map(str, paths):
            share = next((s for s in shares.values() if s["path"] == path), None)
            if share is None:
                name = path.rstrip("/").rsplit("/", 1)[-1] or path
                name = path if name in shares else name
                share = shares[name] = {
                    "name": name,
                    "path": path,
                    "filesystem": pool_of(path),
                    "comment": text(row.get("comment")),
                    "protocols": [],
                    "read_only": bool(row.get("ro")),
                }
            if "NFS" not in share["protocols"]:
                share["protocols"].append("NFS")
            share.setdefault("nfs_clients", []).extend(clients)
    return list(shares.values())


def _guest(row: dict[str, Any], prefix: str, kind: str, node: str) -> Guest | None:
    """A VM, system container or jail (the state is nested or not)."""
    guest_id = text(row.get("id"))
    if guest_id is None:
        return None
    status = row.get("status", row.get("state"))
    if isinstance(status, dict):
        status = status.get("state")
    state = GUEST_STATES.get(str(status).lower())
    macs = []
    for device in _rows(row.get("devices")):
        attributes = {**device, **_dict(device.get("attributes"))}
        if attributes.get("dtype") == "NIC" and (
            mac := normalize_mac(attributes.get("mac"))
        ):
            macs.append(mac)
    return Guest(
        guest_id=f"{prefix}-{guest_id}",
        name=text(row.get("name")) or guest_id,
        kind=kind,
        node=node,
        running=None if state is None else state == "running",
        state=state,
        macs=macs,
    )


def parse_guests(
    vms: Any, instances: Any, containers: Any, jails: Any, node: str
) -> list[Guest]:
    """VMs, Incus instances (25.04), LXC containers (26) and jails (CORE)."""
    rows = [
        *((r, "vm", "vm") for r in _rows(vms)),
        *(
            (r, "virt", "container" if r.get("type") == "CONTAINER" else "vm")
            for r in _rows(instances)
        ),
        *((r, "lxc", "container") for r in _rows(containers)),
        *((r, "jail", "container") for r in _rows(jails)),
    ]
    return [g for row, prefix, kind in rows if (g := _guest(row, prefix, kind, node))]


def parse_apps(apps: Any, host: str) -> tuple[list[Container], list[dict[str, str]]]:
    """Containers of the apps, and the apps with a newer version."""
    containers: list[Container] = []
    updates: list[dict[str, str]] = []
    names: set[str] = set()
    for app in _rows(apps):
        app_name = text(app.get("name")) or text(app.get("id"))
        if not app_name:
            continue
        version = text(app.get("human_version")) or text(app.get("version"))
        if app.get("upgrade_available"):
            latest = text(app.get("latest_version")) or "new version"
        elif app.get("custom_app") and app.get("image_updates_available"):
            latest = "new image"
        else:
            latest = None
        if latest:
            updates.append(
                {"package": app_name, "installed": version or "", "latest": latest}
            )
        workloads = _dict(app.get("active_workloads"))
        for row in _rows(workloads.get("container_details")):
            service = text(row.get("service_name")) or "app"
            name = app_name if service == app_name else f"{app_name}-{service}"
            number = 1
            while name in names:  # several containers of one service
                number += 1
                name = f"{app_name}-{service}-{number}"
            names.add(name)
            image, tag = split_image(text(row.get("image")))
            state = (text(row.get("state")) or "").lower() or None
            if state == "crashed":
                state = "exited"
            elif state == "starting":
                state = "running"
            containers.append(
                Container(
                    name=name,
                    host=host,
                    image=image,
                    tag=tag,
                    version=tag if tag != "latest" else None,
                    running=state == "running" if state else None,
                    state=state,
                    project=app_name,
                    ports=sorted(
                        {
                            port
                            for config in _rows(row.get("port_config"))
                            for binding in _rows(config.get("host_ports"))
                            if (port := to_int(binding.get("host_port")))
                        }
                    ),
                    image_ref=text(row.get("image")),
                )
            )
    return containers, updates


def parse_update(answer: Any) -> str | None:
    """The new version from update.status or update.check_available."""
    answer = _dict(answer)
    status = answer.get("status")
    if isinstance(status, dict):  # update.status, 25.10 and newer
        return text(_dict(status.get("new_version")).get("version"))
    if status != "AVAILABLE":
        return None
    changes = _rows(answer.get("changes"))
    changed = _dict(changes[0].get("new")) if changes else {}
    return text(answer.get("version")) or text(changed.get("version"))


def excess_roles(me: Any) -> list[str]:
    """Roles of the key's user that can change something."""
    roles = _dict(_dict(me).get("privilege")).get("roles")
    if isinstance(roles, dict):  # a set, encoded as {"$set": [...]}
        roles = roles.get("$set")
    names = {str(r) for r in roles} if isinstance(roles, list) else set()
    if "FULL_ADMIN" in names:
        return ["FULL_ADMIN"]
    return sorted(
        r
        for r in names
        if r.endswith("_WRITE") or (r.endswith("_ADMIN") and r != "READONLY_ADMIN")
    )


def clean_version(version: str | None) -> str | None:
    """ "TrueNAS-SCALE-24.10.2" -> "24.10.2"."""
    if not version:
        return None
    return re.sub(r"^TrueNAS-(?:SCALE-)?", "", version)


class TrueNasAdapter(DeviceAdapter):
    """System, drives, pools, shares, VMs and apps of a TrueNAS."""

    adapter_type: ClassVar[str] = "truenas"
    name: ClassVar[str] = "TrueNAS"
    kind: ClassVar[str] = KIND_STORAGE

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Start without remembered answers."""
        super().__init__(session, config)
        self._slow = SlowCache()
        # Methods the running version does not have, not asked again.
        self._missing: set[str] = set()
        self._version: str | None = None

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, API key and (optional) its user."""
        return vol.Schema(
            {
                vol.Required(CONF_URL, default=defaults.get(CONF_URL, "")): str,
                vol.Required(
                    CONF_API_KEY, default=defaults.get(CONF_API_KEY, "")
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(
                    CONF_USERNAME, default=defaults.get(CONF_USERNAME, "")
                ): str,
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

    def _check_address(self) -> None:
        """Refuse http before the key is sent."""
        if not self.base_url.lower().startswith("https://"):
            raise AdapterError(
                "Use an https address: TrueNAS revokes an API key that is sent"
                " over http"
            )

    async def async_get_data(self) -> DeviceData:
        """Log in and read everything this version offers."""
        self._check_address()
        key = str(self.config.get(CONF_API_KEY) or "").strip()
        try:
            async with asyncio.timeout(TIMEOUT):
                ws = await self.session.ws_connect(
                    f"{self.base_url.replace('http', 'ws', 1)}/api/current",
                    max_msg_size=MAX_MESSAGE,
                )
        except aiohttp.WSServerHandshakeError as err:
            if err.status >= 500:  # starting up, not an older version
                raise AdapterError(f"TrueNAS answered HTTP {err.status}") from err
            ws = None
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise AdapterError(
                f"Cannot reach TrueNAS: {err or type(err).__name__}"
            ) from err
        if ws is not None:
            try:
                api = WebSocketApi(ws)
                await self._login(api, key)
                return await self._read(api)
            finally:
                await ws.close()
        return await self._read(RestApi(self.session, self.base_url, key))

    async def _login(self, api: WebSocketApi, key: str) -> None:
        """Log in with the key, with its user name when that is given."""
        username = str(self.config.get(CONF_USERNAME) or "").strip()
        try:
            if username:
                result = await api.call(
                    "auth.login_ex",
                    {
                        "mechanism": "API_KEY_PLAIN",
                        "username": username,
                        "api_key": key,
                    },
                )
                accepted = _dict(result).get("response_type") == "SUCCESS"
            else:
                accepted = await api.call("auth.login_with_api_key", key) is True
        except MethodMissingError as err:
            raise AdapterAuthError(
                "This TrueNAS version needs the user name of the API key too"
            ) from err
        except NotAuthorizedError as err:
            raise AdapterAuthError("TrueNAS rejected the API key") from err
        if not accepted:
            raise AdapterAuthError(
                "TrueNAS rejected the API key (wrong, expired or revoked)"
            )

    async def _optional(self, api: _Api, method: str, *params: Any) -> Any:
        """A call that may fail (other version, no rights) without stopping."""
        if method in self._missing:
            return None
        try:
            return await api.call(method, *params)
        except MethodMissingError:
            self._missing.add(method)
        except AdapterAuthError:
            raise
        except AdapterError as err:
            _LOGGER.debug("%s", err)
        return None

    async def _read(self, api: _Api) -> DeviceData:
        """All calls, in the vendor-neutral shape."""
        try:
            info = _dict(await api.call("system.info"))
            raw_pools = await api.call("pool.query")
        except NotAuthorizedError as err:
            raise AdapterAuthError(
                "The user of this API key may not read the system; give it the"
                " role Readonly Admin"
            ) from err
        except MethodMissingError as err:
            raise AdapterError("This does not look like a TrueNAS") from err
        if not info.get("version"):
            raise AdapterError("This does not look like a TrueNAS")
        if info["version"] != self._version:  # updated: may have other methods
            self._version = info["version"]
            self._missing.clear()
        version = clean_version(text(info["version"]))
        pools = _rows(raw_pools)

        async def optional(method: str, *params: Any) -> Any:
            return await self._optional(api, method, *params)

        async def newest() -> str | None:
            answer = await optional("update.status")
            if answer is None:
                answer = await optional("update.check_available")
            return parse_update(answer)

        disks = await optional("disk.query")
        datasets = await optional(
            "pool.dataset.query",
            [["id", "in", [p.get("name") for p in pools]]],
            {"extra": {"retrieve_children": False}},
        )
        boot = await optional("boot.get_state")
        smb = await optional("sharing.smb.query")
        nfs = await optional("sharing.nfs.query")
        tests = await optional("smart.test.results")
        alerts = await optional("alert.list")
        interfaces = await optional("interface.query")
        vms = await optional("vm.query")
        instances = await optional("virt.instance.query")
        lxc = await optional("container.query")
        jails = await optional("jail.query")
        apps = await optional("app.query")
        me = await optional("auth.me")
        latest = clean_version(await self._slow.get("update", newest))

        name = (text(info.get("hostname")) or self.host or "TrueNAS").split(".")[0]
        filesystems = parse_pools(pools, datasets, boot)
        containers, updates = parse_apps(apps, "nas")
        serial = text(info.get("system_serial"))
        core = "TrueNAS-SCALE" not in str(info["version"]) and re.match(
            r"1[123]\.", version or ""
        )
        return DeviceData(
            kind=self.kind,
            name=name,
            host=self.host,
            manufacturer="TrueNAS",
            model="TrueNAS CORE" if core else "TrueNAS",
            firmware=version,
            serial_number=serial if serial and not _NO_SERIAL.search(serial) else None,
            mac=self._own_mac(interfaces),
            disks=parse_disks(disks, pools, tests, alerts),
            filesystems=filesystems,
            shares=parse_shares(smb, nfs, filesystems),
            updates=updates,
            system_update={
                "title": f"TrueNAS {latest}",
                "installed": version or "",
                "latest": latest,
            }
            if latest and latest != version
            else None,
            guests=parse_guests(vms, instances, lxc, jails, name),
            docker_hosts=[
                DockerHost(key="nas", name=name, address=self.host, online=True)
            ]
            if containers
            else [],
            containers=containers,
            excess_privileges=excess_roles(me),
        )

    def _own_mac(self, interfaces: Any) -> str | None:
        """The MAC of the interface with the address HomeCMDB used."""
        for nic in _rows(interfaces):
            state = _dict(nic.get("state"))
            addresses = {
                a.get("address")
                for a in [*_rows(nic.get("aliases")), *_rows(state.get("aliases"))]
            }
            if self.host in addresses:
                return normalize_mac(state.get("link_address"))
        return None
