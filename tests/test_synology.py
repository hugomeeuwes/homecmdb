"""Tests for the Synology DSM connection."""

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.adapters.nas import (
    disk_health,
    percent_used,
    pool_health,
    version_key,
)
from custom_components.homecmdb.adapters.synology import (
    API_CATALOGUE,
    API_CONTAINER,
    API_FILES,
    API_GUEST,
    API_INFO,
    API_NETWORK,
    API_PACKAGE,
    API_SHARE,
    API_STORAGE,
    API_UPGRADE,
    APIS,
    parse_volumes,
)
from custom_components.homecmdb.connections import create_connection_adapter
from custom_components.homecmdb.const import DOMAIN

BASE = "https://192.168.1.20:5001/webapi"
SYNOLOGY = {
    "id": "syn1",
    "adapter": "synology",
    "url": "192.168.1.20",
    "username": "homecmdb",
    "password": "secret",
    "verify_ssl": False,
}
STORAGE = {
    "disks": [
        {
            "id": "sata1",
            "name": "Drive 1",
            "device": "/dev/sata1",
            "vendor": "WDC     ",
            "model": "WD40EFRX-68N32N0        ",
            "serial": "WD-AAA111",
            "size_total": "4000787030016",
            "smart_status": "normal",
            "status": "normal",
            "remain_life": -1,
            "diskType": "SATA",
            "exceed_bad_sector_thr": False,
            "below_remain_life_thr": False,
        },
        {
            "id": "sata2",
            "device": "/dev/sata2",
            "vendor": "WDC",
            "model": "WD40EFRX-68N32N0",
            "serial": "WD-BBB222",
            "size_total": "4000787030016",
            "smart_status": "failing",
            "diskType": "SATA",
        },
        {
            "id": "nvme0n1",
            "device": "/dev/nvme0n1",
            "vendor": "Samsung",
            "model": "SSD 970",
            "serial": "S4NVME",
            "size_total": "500107862016",
            "smart_status": "normal",
            "remain_life": {"trustable": True, "value": 8},
            "diskType": "M.2 NVMe",
        },
    ],
    "storagePools": [
        {"id": "reuse_1", "disks": ["sata1", "sata2"], "status": "degrade"},
        {"id": "reuse_2", "disks": ["nvme0n1"], "status": "normal"},
    ],
    "volumes": [
        {
            "id": "volume_1",
            "vol_path": "/volume1",
            "pool_path": "reuse_1",
            "device_type": "raid_1",
            "fs_type": "btrfs",
            "status": "degrade",
            "size": {"total": "4000", "used": "1000"},
        },
        {
            "id": "volume_2",
            "vol_path": "/volume2",
            "pool_path": "reuse_2",
            "device_type": "basic",
            "fs_type": "ext4",
            "status": "normal",
            "size": {"total": "1000", "used": "960"},
        },
    ],
}
ANSWERS = {
    (API_STORAGE, "load_info"): STORAGE,
    (API_INFO, "getinfo"): {
        "model": "DS920+",
        "serial": "2030ABC123",
        "version": "69057",
        "version_string": "DSM 7.2.1-69057 Update 5",
    },
    (API_NETWORK, "list"): {
        "hostname": "diskstation",
        "interfaces": [
            {"id": "eth1", "ip": [], "mac": "00-11-32-aa-bb-02"},
            {
                "id": "eth0",
                "ip": [{"address": "192.168.1.20", "netmask": "255.255.255.0"}],
                "mac": "00-11-32-aa-bb-01",
            },
        ],
    },
    (API_SHARE, "list"): {
        "shares": [{"name": "photo", "vol_path": "/volume1", "desc": ""}],
        "total": 1,
    },
    (API_PACKAGE, "list"): {
        "packages": [
            {
                "id": "ContainerManager",
                "name": "Container Manager",
                "version": "20.10.23-1437",
            },
            {"id": "Photos", "name": "Synology Photos", "version": "1.10.0-0002"},
        ]
    },
    (API_CATALOGUE, "list"): {
        "packages": [
            {"id": "ContainerManager", "version": "24.0.2-1535"},
            {"id": "Photos", "version": "1.9.0-0003"},
        ]
    },
    (API_UPGRADE, "check"): {
        "update": {"available": True, "version": "DSM 7.2.2-72806"}
    },
    (API_GUEST, "list"): {
        "guests": [
            {
                "guest_id": "g-1",
                "guest_name": "debian",
                "status": "running",
                "vnics": [{"mac": "02:11:32:00:00:01"}],
            },
            {"guest_id": "g-2", "guest_name": "test", "status": "shutdown"},
        ]
    },
    (API_CONTAINER, "list"): {
        "containers": [
            {
                "id": "c1",
                "name": "paperless",
                "image": "ghcr.io/paperless-ngx/paperless-ngx:2.13",
                "status": "running",
                "State": {"Status": "running"},
                "Labels": {"com.docker.compose.project": "docs"},
                "NetworkSettings": {
                    "Ports": {
                        "8000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8010"}],
                        "9000/tcp": None,
                    }
                },
            },
            {"id": "c2", "name": "old", "image": "nginx:latest", "status": "stopped"},
        ]
    },
}


def _mock(
    aioclient_mock: AiohttpClientMocker,
    calls: list,
    *,
    login: dict | None = None,
    answers: dict | None = None,
    apis: set[str] | None = None,
) -> None:
    """A DSM that checks the session on every call."""
    answers = ANSWERS if answers is None else answers

    def reply(method, url, body):
        return AiohttpClientMockResponse(method, url, json=body)

    async def query(method, url, data):
        return reply(
            method,
            url,
            {
                "success": True,
                "data": {
                    api: {"maxVersion": 7, "minVersion": 1, "path": "entry.cgi"}
                    for api in (APIS if apis is None else apis)
                },
            },
        )

    async def post(method, url, data):
        calls.append((data["api"], data["method"]))
        assert "passwd" not in url.query
        if login is not None or data["passwd"] != "secret":
            return reply(
                method, url, login or {"success": False, "error": {"code": 400}}
            )
        return reply(method, url, {"success": True, "data": {"sid": "s1"}})

    async def get(method, url, data):
        key = (url.query["api"], url.query["method"])
        calls.append(key)
        if url.query.get("_sid") != "s1":
            return reply(method, url, {"success": False, "error": {"code": 119}})
        answer = answers.get(key)
        if isinstance(answer, int):
            return reply(method, url, {"success": False, "error": {"code": answer}})
        return reply(method, url, {"success": True, "data": answer})

    aioclient_mock.get(f"{BASE}/query.cgi", side_effect=query)
    aioclient_mock.post(f"{BASE}/entry.cgi", side_effect=post)
    aioclient_mock.get(f"{BASE}/entry.cgi", side_effect=get)


async def _setup(hass: HomeAssistant, *connections: dict):
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": list(connections)})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_synology(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Everything a Synology reports, placed on the right items."""
    calls: list = []
    _mock(aioclient_mock, calls)
    inv = await _setup(hass, SYNOLOGY)
    by_name = {c.name: c for c in inv.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}

    nas = by_name["diskstation"]
    assert (nas.manufacturer, nas.model) == ("Synology", "DS920+")
    assert nas.firmware == "7.2.1-69057 Update 5"
    assert nas.serial_number == "2030ABC123"
    assert [i.address for i in nas.interfaces] == ["00:11:32:aa:bb:01"]
    assert calls[-1] == ("SYNO.API.Auth", "logout")

    drive = by_name["WDC WD40EFRX-68N32N0 (sata1, diskstation)"]
    assert drive.storage == {
        "device": "sata1",
        "size": 4000787030016,
        "smart": "GOOD",
        "type": "SATA",
    }
    ssd = by_name["Samsung SSD 970 (nvme0n1, diskstation)"]
    assert ssd.storage["wearout"] == 8
    assert (drive.ci_id, "part_of", nas.ci_id) in rels

    # A volume on one drive is part of that drive, a RAID of the NAS.
    raid = by_name["volume_1 (diskstation)"]
    single = by_name["volume_2 (diskstation)"]
    assert (raid.ci_id, "part_of", nas.ci_id) in rels
    assert (single.ci_id, "part_of", ssd.ci_id) in rels
    assert raid.storage["filesystem"]["used_percent"] == 25
    share = by_name["photo (diskstation)"]
    assert share.storage["share"]["path"] == "/volume1/photo"
    assert share.storage["share"]["filesystem"] == "volume_1"

    vm = by_name["debian"]
    assert (vm.ci_class, vm.run_state) == ("virtual_machine", "running")
    assert by_name["test"].run_state == "stopped"
    assert (vm.ci_id, "runs_on", nas.ci_id) in rels

    engine = by_name["Docker (diskstation)"]
    container = by_name["paperless"]
    assert engine.firmware == "20.10.23-1437"
    assert (engine.ci_id, "runs_on", nas.ci_id) in rels
    assert (container.ci_id, "runs_on", engine.ci_id) in rels
    assert (container.ci_id, "part_of", by_name["docs"].ci_id) in rels
    assert container.container["ports"] == [8010]
    assert container.firmware == "2.13"
    assert by_name["old"].run_state == "stopped"

    inv.problems.async_evaluate()
    found = {p.key: p for p in inv.problems.problems.values()}
    storage = {
        p.details["name"]: p.severity
        for p in found.values()
        if p.rule == "storage_problem"
    }
    assert storage == {
        "volume_1: degrade": "error",
        "volume_2: 96%": "error",
        "SMART: FAILING": "error",
        "SSD wear: 8% life left": "warning",
    }
    system = found[f"update_available:{nas.ci_id}:system"]
    assert system.details["latest_version"] == "7.2.2-72806"
    # Only the package with a really newer version (1.10 > 1.9).
    packages = found[f"update_available:{nas.ci_id}:packages"]
    assert packages.details["packages"] == ["Container Manager"]
    assert not [p for p in found.values() if p.rule == "connection_privileges"]


async def test_stable_and_slow_calls_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A second read makes no new items and asks Synology's servers nothing."""
    calls: list = []
    _mock(aioclient_mock, calls)
    inv = await _setup(hass, SYNOLOGY)
    before = set(inv.cis)
    calls.clear()
    await inv.connections["syn1"].async_refresh()
    await hass.async_block_till_done()
    assert set(inv.cis) == before
    assert (API_STORAGE, "load_info") in calls
    assert (API_UPGRADE, "check") not in calls
    assert (API_CATALOGUE, "list") not in calls


@pytest.mark.parametrize("docker_first", [True, False])
async def test_docker_connection_wins(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, docker_first: bool
) -> None:
    """Containers are not listed twice when Docker is connected as well."""
    _mock(aioclient_mock, [])
    proxy = "http://192.168.1.20:2375"
    aioclient_mock.get(f"{proxy}/info", json={"Name": "diskstation"})
    aioclient_mock.get(f"{proxy}/version", json={"Version": "24.0.2"})
    aioclient_mock.get(
        f"{proxy}/containers/json",
        json=[{"Names": ["/paperless"], "Image": "x:1", "State": "running"}],
    )
    aioclient_mock.post(
        f"{proxy}/containers/homecmdb-write-probe-does-not-exist/start", status=403
    )
    docker = {
        "id": "a" if docker_first else "z",
        "adapter": "docker",
        "url": "192.168.1.20:2375",
    }
    inv = await _setup(hass, SYNOLOGY, docker)
    containers = [c for c in inv.cis.values() if c.ci_class == "container"]
    assert [(c.name, c.connection) for c in containers] == [("paperless", "docker")]
    (engine,) = [c for c in inv.cis.values() if c.model == "Docker Engine"]
    nas = next(c for c in inv.cis.values() if c.model == "DS920+")
    assert (engine.ci_id, "runs_on", nas.ci_id) in {
        (r.from_ci, r.type, r.to_ci) for r in inv.relationships
    }


async def test_docker_connection_not_reachable_yet(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Also no duplicates while the Docker connection cannot be read."""
    _mock(aioclient_mock, [])
    aioclient_mock.get("http://192.168.1.20:2375/info", status=500)
    inv = await _setup(
        hass, SYNOLOGY, {"id": "d", "adapter": "docker", "url": "192.168.1.20:2375"}
    )
    assert not [c for c in inv.cis.values() if c.ci_class == "container"]


async def test_account_that_can_open_files(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """More rights than needed are reported on the NAS."""
    answers = {**ANSWERS, (API_FILES, "list_share"): {"shares": [{"name": "photo"}]}}
    _mock(aioclient_mock, [], answers=answers)
    inv = await _setup(hass, SYNOLOGY)
    inv.problems.async_evaluate()
    (problem,) = [
        p for p in inv.problems.problems.values() if p.rule == "connection_privileges"
    ]
    assert inv.cis[problem.ci_ids[0]].model == "DS920+"
    assert "File Station" in problem.details["privileges"][0]


@pytest.mark.parametrize(
    ("code", "expected"),
    [(400, "wrong user name"), (403, "2-step"), (407, "blocked"), (999, "error 999")],
)
async def test_refused_login(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, code: int, expected: str
) -> None:
    """The reason of a refused login is told."""
    _mock(aioclient_mock, [], login={"success": False, "error": {"code": code}})
    adapter = create_connection_adapter(hass, SYNOLOGY)
    with pytest.raises(AdapterAuthError, match=expected):
        await adapter.async_get_data()


async def test_not_an_administrator(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without the administrators group there is no storage; still logs out."""
    calls: list = []
    _mock(aioclient_mock, calls, answers={**ANSWERS, (API_STORAGE, "load_info"): 105})
    adapter = create_connection_adapter(hass, SYNOLOGY)
    with pytest.raises(AdapterAuthError, match="administrators"):
        await adapter.async_get_data()
    assert calls[-1] == ("SYNO.API.Auth", "logout")


async def test_small_nas(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without VMs, containers and with refused extras the rest still works."""
    _mock(
        aioclient_mock,
        [],
        apis={"SYNO.API.Auth", API_INFO, API_STORAGE, API_SHARE},
        answers={**ANSWERS, (API_SHARE, "list"): 117},
    )
    data = await create_connection_adapter(hass, SYNOLOGY).async_get_data()
    assert data.name == "DS920+"
    assert len(data.disks) == 3 and len(data.filesystems) == 2
    assert not (data.shares or data.guests or data.docker_hosts or data.updates)


async def test_not_a_synology(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Another web server gives an error, not a login attempt."""
    aioclient_mock.get(f"{BASE}/query.cgi", text="<html></html>")
    with pytest.raises(AdapterError):
        await create_connection_adapter(hass, SYNOLOGY).async_get_data()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("nas.lan", "https://nas.lan:5001"),
        ("nas.lan:5443", "https://nas.lan:5443"),
        ("http://nas.lan:5000/", "http://nas.lan:5000"),
        ("[fd00::1]", "https://[fd00::1]:5001"),
    ],
)
async def test_address(hass: HomeAssistant, url: str, expected: str) -> None:
    """The default scheme and port."""
    adapter = create_connection_adapter(hass, {**SYNOLOGY, "url": url})
    assert adapter.base_url == expected


def test_health_words() -> None:
    """Unknown words are no alarm for volumes, but are for drives."""
    assert pool_health("normal") is pool_health("data_scrubbing") is None
    assert pool_health("DEGRADED") == "degraded"
    assert disk_health("normal") == disk_health("PASSED") == "GOOD"
    assert disk_health("not_supported") is disk_health(None) is None
    assert disk_health("critical") == "CRITICAL"
    assert percent_used(0, 0) is percent_used(None, 1) is None
    assert version_key("1.10-0002") > version_key("1.9-0003")
    assert parse_volumes({"volumes": [{"id": "volume_1"}]})[0]["used_percent"] is None
