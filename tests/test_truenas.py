"""Tests for the TrueNAS connection (WebSocket and REST)."""

import json
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.adapters.truenas import (
    TrueNasAdapter,
    clean_version,
    excess_roles,
    parse_apps,
    parse_disks,
    parse_guests,
    parse_shares,
    parse_update,
)
from custom_components.homecmdb.connections import create_connection_adapter
from custom_components.homecmdb.const import DOMAIN

KEY = "1-abcdef"
TRUENAS = {
    "id": "tn1",
    "adapter": "truenas",
    "url": "192.168.1.30",
    "api_key": KEY,
    "verify_ssl": False,
}


def _drive(name: str, status: str = "ONLINE") -> dict[str, Any]:
    return {"type": "DISK", "disk": name, "status": status, "children": []}


POOLS = [
    {
        "name": "tank",
        "path": "/mnt/tank",
        "status": "DEGRADED",
        "healthy": False,
        "size": 9999,
        "allocated": 5000,
        "free": 4999,
        "topology": {
            "data": [
                {
                    "type": "MIRROR",
                    "status": "DEGRADED",
                    "children": [_drive("sda"), _drive("sdb", "FAULTED")],
                }
            ],
            "cache": [_drive("nvme0n1")],
            "spare": [],
        },
    }
]
BASE = {
    "disk.query": [
        {
            "name": "sda",
            "serial": "AAA111",
            "model": "WD40",
            "size": 4000,
            "type": "HDD",
        },
        {
            "name": "sdb",
            "serial": "BBB222",
            "model": "WD40",
            "size": 4000,
            "type": "HDD",
        },
        {"name": "sdab", "serial": "CCC333", "model": "WD40", "size": 4000},
    ],
    "pool.query": POOLS,
    "pool.dataset.query": [
        {
            "id": "tank",
            "used": {"parsed": 910, "rawvalue": "910"},
            "available": {"parsed": 90, "rawvalue": "90"},
        }
    ],
    "boot.get_state": {
        "name": "boot-pool",
        "status": "ONLINE",
        "allocated": 10,
        "free": 90,
        "topology": {"data": [_drive("sdab")]},
    },
    "sharing.smb.query": [
        {"name": "media", "path": "/mnt/tank/media", "enabled": True, "ro": True},
        {"name": "off", "path": "/mnt/tank/off", "enabled": False},
    ],
    "sharing.nfs.query": [
        {
            "path": "/mnt/tank/media",
            "enabled": True,
            "networks": ["192.168.1.0/24"],
            "hosts": [],
        },
        {"path": "/mnt/tank/backup", "enabled": True, "networks": [], "hosts": ["pve"]},
    ],
    "vm.query": [
        {
            "id": 3,
            "name": "ubuntu",
            "status": {"state": "RUNNING", "pid": 1},
            "devices": [
                {"attributes": {"dtype": "NIC", "mac": "00:a0:98:11:22:33"}},
                {"attributes": {"dtype": "DISK"}},
            ],
        }
    ],
    "interface.query": [
        {
            "name": "enp1s0",
            "state": {
                "link_address": "AC:1F:6B:00:00:01",
                "aliases": [{"type": "INET", "address": "192.168.1.30"}],
            },
        }
    ],
}
SCALE = {
    **BASE,
    "system.info": {
        "version": "25.10.1",
        "hostname": "truenas.lan",
        "system_serial": "To Be Filled By O.E.M.",
    },
    "alert.list": [
        {
            "klass": "SMART",
            "level": "CRITICAL",
            "dismissed": False,
            "formatted": "Device: /dev/sda [SAT], 8 Currently unreadable sectors",
        }
    ],
    "app.query": [
        {
            "name": "immich",
            "id": "immich",
            "state": "RUNNING",
            "version": "1.8.0",
            "human_version": "v2.1_1.8.0",
            "upgrade_available": True,
            "latest_version": "1.9.0",
            "active_workloads": {
                "containers": 2,
                "container_details": [
                    {
                        "service_name": "server",
                        "image": "ghcr.io/immich-app/immich-server:v2.1",
                        "state": "running",
                        "port_config": [
                            {
                                "container_port": 2283,
                                "protocol": "tcp",
                                "host_ports": [
                                    {"host_port": 30041, "host_ip": "0.0.0.0"},
                                    {"host_port": 30041, "host_ip": "::"},
                                ],
                            }
                        ],
                    },
                    {
                        "service_name": "permissions",
                        "image": "ixsystems/container-utils:1.0",
                        "state": "exited",
                    },
                ],
            },
        }
    ],
    "container.query": [
        {"id": 7, "name": "dns", "status": {"state": "STOPPED"}, "devices": []}
    ],
    "update.status": {
        "code": "NORMAL",
        "status": {"current_version": {}, "new_version": {"version": "25.10.2"}},
    },
    "auth.me": {
        "pw_name": "homecmdb",
        "privilege": {"roles": {"$set": ["READONLY_ADMIN", "DISK_READ"]}},
    },
}
CORE = {
    **BASE,
    "system.info": {
        "version": "TrueNAS-13.0-U6.1",
        "hostname": "freenas.local",
        "system_serial": "S15317",
    },
    "smart.test.results": [
        {
            "disk": "sda",
            "tests": [
                {"num": 2, "status": "RUNNING"},
                {"num": 1, "status": "SUCCESS"},
            ],
        }
    ],
    "alert.list": [],
    "jail.query": [{"id": "plex", "state": "up", "release": "13.2-RELEASE"}],
    "update.check_available": {
        "status": "AVAILABLE",
        "changes": [
            {
                "operation": "upgrade",
                "old": {"name": "TrueNAS", "version": "TrueNAS-13.0-U6.1"},
                "new": {"name": "TrueNAS", "version": "TrueNAS-13.0-U6.2"},
            }
        ],
    },
}


class FakeTrueNas:
    """A TrueNAS that speaks the WebSocket API."""

    def __init__(self, answers: dict[str, Any], *, legacy_login: bool = True) -> None:
        self.answers = answers
        self.legacy_login = legacy_login
        self.calls: list[str] = []
        self.rest_calls = 0

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        logged_in = False
        # An event nobody asked for must not be taken for an answer.
        await ws.send_json({"jsonrpc": "2.0", "method": "collection_update"})
        async for message in ws:
            call = json.loads(message.data)
            method, params = call["method"], call["params"]
            self.calls.append(method)
            answer: dict[str, Any] = {"jsonrpc": "2.0", "id": call["id"]}
            if method == "auth.login_with_api_key" and self.legacy_login:
                logged_in = params == [KEY]
                answer["result"] = logged_in
            elif method == "auth.login_ex":
                logged_in = (
                    params[0]["api_key"] == KEY and params[0]["username"] == "homecmdb"
                )
                answer["result"] = {
                    "response_type": "SUCCESS" if logged_in else "AUTH_ERR"
                }
            elif method not in self.answers:
                answer["error"] = {"code": -32601, "message": "Method not found"}
            elif not logged_in or self.answers[method] == "EACCES":
                answer["error"] = {
                    "code": -32001,
                    "message": "Method call error",
                    "data": {"errname": "EACCES", "reason": "[EACCES] Not authorized"},
                }
            else:
                answer["result"] = self.answers[method]
            await ws.send_json(answer)
        return ws

    async def rest(self, request: web.Request) -> web.Response:
        self.rest_calls += 1
        return web.json_response({}, status=500)


@pytest.fixture
async def connect(hass: HomeAssistant, socket_enabled, monkeypatch):
    """An adapter that talks to a FakeTrueNas on this machine, without TLS."""
    servers: list[TestServer] = []
    sessions: list[aiohttp.ClientSession] = []

    async def start(fake: FakeTrueNas, **config: Any) -> TrueNasAdapter:
        app = web.Application()
        app.router.add_get("/api/current", fake.websocket)
        app.router.add_get("/api/v2.0/{path:.*}", fake.rest)
        server = TestServer(app)
        await server.start_server()
        servers.append(server)
        session = aiohttp.ClientSession()
        sessions.append(session)
        monkeypatch.setattr(TrueNasAdapter, "_check_address", lambda self: None)
        monkeypatch.setattr(
            TrueNasAdapter,
            "base_url",
            property(lambda self: f"http://127.0.0.1:{server.port}"),
        )
        return TrueNasAdapter(session, {**TRUENAS, **config})

    yield start
    for session in sessions:
        await session.close()
    for server in servers:
        await server.close()


async def test_websocket(hass: HomeAssistant, connect) -> None:
    """TrueNAS 25.04 and newer."""
    fake = FakeTrueNas(SCALE)
    adapter = await connect(fake)
    data = await adapter.async_get_data()
    assert (data.name, data.model, data.firmware) == ("truenas", "TrueNAS", "25.10.1")
    assert data.serial_number is None  # never filled in by the maker
    assert data.mac == "ac:1f:6b:00:00:01"
    assert data.system_update["latest"] == "25.10.2"
    assert data.excess_privileges == []
    # A SMART alert about sda is not about sdab; sdb is bad in its pool.
    assert {d["device"]: d["smart"] for d in data.disks} == {
        "sda": "ALERT",
        "sdb": "FAULTED",
        "sdab": None,
    }
    tank, boot = data.filesystems
    assert tank["used_percent"] == 91  # of the dataset, not of the raw pool
    assert (tank["size"], tank["raid"], tank["disk"]) == (1000, "MIRROR", None)
    assert tank["health"] == "degraded"
    assert (boot["disk"], boot["used_percent"], boot["health"]) == ("sdab", 10, None)
    assert [(g.guest_id, g.kind, g.state) for g in data.guests] == [
        ("vm-3", "vm", "running"),
        ("lxc-7", "container", "stopped"),
    ]
    assert data.updates == [
        {"package": "immich", "installed": "v2.1_1.8.0", "latest": "1.9.0"}
    ]

    # Again: missing methods and the update server are left alone.
    fake.calls.clear()
    await adapter.async_get_data()
    assert "pool.query" in fake.calls
    assert not {"jail.query", "smart.test.results", "update.status"} & set(fake.calls)
    assert fake.rest_calls == 0


async def test_login(hass: HomeAssistant, connect) -> None:
    """The key alone, or with its user where TrueNAS wants that."""
    with pytest.raises(AdapterAuthError, match="rejected"):
        await (await connect(FakeTrueNas(SCALE), api_key="1-x")).async_get_data()
    new = FakeTrueNas(SCALE, legacy_login=False)
    with pytest.raises(AdapterAuthError, match="user name"):
        await (await connect(new)).async_get_data()
    data = await (await connect(new, username="homecmdb")).async_get_data()
    assert data.name == "truenas"
    with pytest.raises(AdapterAuthError, match="rejected"):
        await (await connect(new, username="other")).async_get_data()


async def test_rights(hass: HomeAssistant, connect) -> None:
    """Too few rights explain themselves, too many are reported."""
    fake = FakeTrueNas({**SCALE, "pool.query": "EACCES"})
    with pytest.raises(AdapterAuthError, match="Readonly Admin"):
        await (await connect(fake)).async_get_data()
    # One refused part does not stop the rest.
    fake = FakeTrueNas({**SCALE, "vm.query": "EACCES"})
    data = await (await connect(fake)).async_get_data()
    assert [g.name for g in data.guests] == ["dns"]
    assert data.disks


def _mock_rest(aioclient_mock: AiohttpClientMocker, answers: dict[str, Any]) -> None:
    from custom_components.homecmdb.adapters.truenas import REST_PATHS, REST_POST

    for method, path in REST_PATHS.items():
        mock = aioclient_mock.post if method in REST_POST else aioclient_mock.get
        url = f"https://192.168.1.30/api/v2.0/{path}"
        if method in answers:
            mock(url, json=answers[method])
        else:
            mock(url, status=404)


@pytest.fixture
def no_websocket(monkeypatch):
    """A TrueNAS without the WebSocket API (``status`` of the handshake)."""

    def use(status: int = 404) -> None:
        async def refused(*args, **kwargs):
            raise aiohttp.WSServerHandshakeError(None, (), status=status)

        monkeypatch.setattr(
            "pytest_homeassistant.test_util.aiohttp.AiohttpClientMocker.create_session",
            _with_ws(refused),
        )

    return use


def _with_ws(ws_connect):
    original = AiohttpClientMocker.create_session

    def create_session(self, loop):
        session = original(self, loop)
        object.__setattr__(session, "ws_connect", ws_connect)
        return session

    return create_session


async def test_core_in_inventory(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, no_websocket
) -> None:
    """CORE over REST, and what it becomes in HomeCMDB."""
    no_websocket()
    _mock_rest(aioclient_mock, CORE)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [TRUENAS]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    by_name = {c.name: c for c in inv.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}

    nas = by_name["freenas"]
    assert (nas.model, nas.firmware) == ("TrueNAS CORE", "13.0-U6.1")
    assert nas.serial_number == "S15317"
    assert by_name["WD40 (sda, freenas)"].storage["smart"] == "PASSED"
    boot = by_name["boot-pool (freenas)"]
    drive = by_name["WD40 (sdab, freenas)"]
    assert (boot.ci_id, "part_of", drive.ci_id) in rels
    assert (by_name["tank (freenas)"].ci_id, "part_of", nas.ci_id) in rels
    jail = by_name["plex"]
    assert (jail.ci_class, jail.run_state) == ("container", "running")
    assert (jail.ci_id, "runs_on", nas.ci_id) in rels
    assert (by_name["ubuntu"].ci_id, "runs_on", nas.ci_id) in rels
    media = by_name["media (freenas)"].storage["share"]
    assert media["protocols"] == ["SMB", "NFS"]
    assert media["read_only"] and media["filesystem"] == "tank"

    inv.problems.async_evaluate()
    problems = [p for p in inv.problems.problems.values() if p.severity != "info"]
    names = {p.details.get("name") for p in problems if p.rule == "storage_problem"}
    assert names == {"tank: degraded", "tank: 91%", "SMART: FAULTED"}
    (update,) = [p for p in problems if p.rule == "update_available"]
    assert update.details["latest_version"] == "13.0-U6.2"


async def test_rest_only_for_older_versions(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, no_websocket
) -> None:
    """A TrueNAS that is starting is not asked over REST; a bad key is told."""
    no_websocket(502)
    adapter = create_connection_adapter(hass, TRUENAS)
    with pytest.raises(AdapterError, match="502"):
        await adapter.async_get_data()
    assert aioclient_mock.call_count == 0

    aioclient_mock.get("https://192.168.1.30/api/v2.0/system/info", status=401)
    api_error = None
    from custom_components.homecmdb.adapters.truenas import RestApi

    try:
        await adapter._read(RestApi(adapter.session, adapter.base_url, "bad"))
    except AdapterAuthError as err:
        api_error = err
    assert "rejected" in str(api_error)


async def test_never_over_http(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The key would be revoked."""
    adapter = create_connection_adapter(hass, {**TRUENAS, "url": "http://192.168.1.30"})
    with pytest.raises(AdapterError, match="https"):
        await adapter.async_get_data()
    assert aioclient_mock.call_count == 0


def test_apps() -> None:
    """Containers per app; custom apps also when only an image is newer."""
    containers, updates = parse_apps(SCALE["app.query"], "nas")
    assert [(c.name, c.state, c.project, c.ports) for c in containers] == [
        ("immich-server", "running", "immich", [30041]),
        ("immich-permissions", "exited", "immich", []),
    ]
    _, updates = parse_apps(
        [
            {"name": "a", "custom_app": True, "image_updates_available": True},
            {"name": "b", "custom_app": False, "image_updates_available": True},
        ],
        "nas",
    )
    assert [u["package"] for u in updates] == ["a"]
    twice = {"container_details": [{"service_name": "w"}, {"service_name": "w"}]}
    containers, _ = parse_apps([{"name": "x", "active_workloads": twice}], "nas")
    assert [c.name for c in containers] == ["x-w", "x-w-2"]


def test_small_parsers() -> None:
    """Versions, updates, roles, shares of CORE 12, Incus instances."""
    assert clean_version("TrueNAS-SCALE-24.10.2") == "24.10.2"
    assert clean_version("TrueNAS-13.0-U6.1") == "13.0-U6.1"
    assert parse_update({"status": "UNAVAILABLE"}) is None
    assert parse_update({"status": {"new_version": None}}) is None
    assert parse_update({"status": "AVAILABLE", "version": "24.10.2"}) == "24.10.2"
    assert excess_roles({"privilege": {"roles": {"$set": ["FULL_ADMIN", "X"]}}}) == [
        "FULL_ADMIN"
    ]
    assert excess_roles({"privilege": {"roles": ["POOL_READ", "VM_WRITE"]}}) == [
        "VM_WRITE"
    ]
    assert excess_roles(None) == []
    shares = parse_shares([], [{"paths": ["/mnt/a/x", "/mnt/b/x"]}], [])
    assert [s["name"] for s in shares] == ["x", "/mnt/b/x"]
    guests = parse_guests(
        None,
        [
            {"id": "web", "name": "web", "type": "CONTAINER", "status": "RUNNING"},
            {"id": "win", "name": "win", "type": "VM", "status": "STOPPED"},
        ],
        None,
        None,
        "nas",
    )
    assert [(g.kind, g.state) for g in guests] == [
        ("container", "running"),
        ("vm", "stopped"),
    ]
    failed = [{"disk": "sda", "tests": [{"status": "FAILED"}, {"status": "SUCCESS"}]}]
    virtual = [{"name": "sda", "model": "QEMU HARDDISK"}, {"name": "sda"}]
    assert [d["smart"] for d in parse_disks(virtual, [], failed, None)] == [
        None,
        "FAILED",
    ]
