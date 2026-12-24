"""Tests for the Unraid connection."""

import copy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.adapters.unraid import (
    excess_rights,
    parse_disks,
    parse_filesystems,
    split_drive_id,
)
from custom_components.homecmdb.connections import create_connection_adapter
from custom_components.homecmdb.const import DOMAIN

UNRAID = {
    "id": "ur1",
    "adapter": "unraid",
    "url": "192.168.1.40",
    "api_key": "secret",
    "verify_ssl": False,
}
URL = "https://192.168.1.40/graphql"
SERVER = "a1b2c3"


def _drive(name: str, device: str | None, drive_id: str, **extra: Any) -> dict:
    return {
        "id": f"{SERVER}:{drive_id}",
        "name": name,
        "device": device,
        "size": 3907018532,
        "status": "DISK_OK",
        "rotational": True,
        **extra,
    }


INFO = {
    "system": {
        "manufacturer": "To Be Filled By O.E.M.",
        "model": "To Be Filled By O.E.M.",
        "serial": "To Be Filled By O.E.M.",
    },
    "baseboard": {"manufacturer": "ASRock", "model": "B450M", "serial": "M80-1"},
    "os": {"hostname": "Tower"},
    "versions": {"core": {"unraid": "7.2.4"}},
}
ARRAY = {
    "state": "STARTED",
    "capacity": {"kilobytes": {"free": "1000", "used": "3000", "total": "4000"}},
    "boot": {
        "id": f"{SERVER}:Ultra_Fit",
        "name": "flash",
        "device": "sda",
        "size": 30031250,
        "status": "DISK_OK",
        "fsSize": 1000,
        "fsUsed": 100,
        "fsFree": 900,
        "fsType": "vfat",
    },
    "parities": [
        _drive("parity", "sdb", "WDC_WD40EFRX-68N32N0_WD-WCC7K1234567"),
        _drive("parity2", None, "", status="DISK_NP"),
    ],
    "disks": [
        _drive("disk1", "sdc", "ST4000VN008-2DR166_ZDH12345"),
        _drive("disk2", None, "", status="DISK_NP_DSBL"),
    ],
    "caches": [
        _drive(
            "cache",
            "nvme0n1",
            "Samsung_SSD_970_EVO_1TB_S5H9NX0N123456",
            rotational=False,
            fsSize=1000,
            fsUsed=0,
            fsFree=50,
            fsType="ZFS",
        ),
        _drive("cache2", "nvme1n1", "Samsung_SSD_970_EVO_1TB_S5H9NX0N654321"),
        _drive("fast", "sdd", "CT500MX500_2010E299", fsSize=1000, fsFree=600),
    ],
}
CONTAINERS = [
    {
        "names": ["/plex"],
        "image": "lscr.io/linuxserver/plex:1.41",
        "imageId": f"{SERVER}:sha256:abc",
        "state": "RUNNING",
        "labels": {"com.docker.compose.project": "media"},
        "networkSettings": {"Networks": {"br0": {"MacAddress": "02:42:c0:a8:01:32"}}},
        "ports": [{"publicPort": 32400}, {"publicPort": None}],
        "hostConfig": {"networkMode": "br0"},
    },
    {"names": ["/old"], "image": "old", "imageId": "x", "state": "EXITED"},
]
#: First field of a query -> its answer.
ANSWERS: dict[str, Any] = {
    "info": INFO,
    "array": ARRAY,
    "shares": [{"name": "media", "comment": "Films"}, {"name": "backup"}],
    "vms": {
        "domains": [
            {"id": f"{SERVER}:11-22", "name": "Windows", "state": "RUNNING"},
            {"id": f"{SERVER}:33-44", "name": "Test", "state": "SHUTOFF"},
        ]
    },
    "docker": {"containers": CONTAINERS},
    "networkInterfaces": [
        {"ipAddress": "10.0.0.1", "macAddress": "00:11:22:33:44:00"},
        {"ipAddress": "192.168.1.40", "macAddress": "00:11:22:33:44:55"},
    ],
    "me": {"roles": ["VIEWER"], "permissions": []},
}


def _mock(
    aioclient_mock: AiohttpClientMocker,
    answers: dict[str, Any],
    url: str = URL,
) -> list[str]:
    """Answer GraphQL queries; a part that is missing gives an error."""
    asked: list[str] = []

    async def answer(method, url, data):
        query = data["query"]
        field = query.replace("{", " ").split()[1]
        asked.append(query)
        if "isUpdateAvailable" in query and field in answers:
            rows = [{"names": ["/plex"], "isUpdateAvailable": True}]
            body: dict[str, Any] = {"data": {"docker": {"containers": rows}}}
        elif isinstance(value := answers.get(field), str):
            body = {
                "data": None,
                "errors": [{"message": value, "extensions": {"code": value}}],
            }
        elif value is None:
            body = {"data": {field: None}, "errors": [{"message": "not available"}]}
        else:
            body = {"data": {field: value}}
        return AiohttpClientMockResponse(method, url, json=body)

    aioclient_mock.post(url, side_effect=answer)
    return asked


async def test_read(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Everything a Viewer key can see, without waking a drive."""
    asked = _mock(aioclient_mock, ANSWERS)
    adapter = create_connection_adapter(hass, UNRAID)
    data = await adapter.async_get_data()

    assert (data.name, data.firmware) == ("Tower", "7.2.4")
    assert (data.manufacturer, data.model) == ("ASRock", "B450M")
    assert data.mac == "00:11:22:33:44:55"
    assert data.excess_privileges == []
    assert [(d["device"], d["smart"], d["type"]) for d in data.disks] == [
        ("sdb", "GOOD", "HDD"),
        ("sdc", "GOOD", "HDD"),
        ("nvme0n1", "GOOD", "SSD"),
        ("nvme1n1", "GOOD", "HDD"),
        ("sdd", "GOOD", "HDD"),
        ("sda", "GOOD", None),
    ]
    assert data.disks[0]["serial"] == "WD-WCC7K1234567"
    assert data.disks[0]["size"] == 3907018532 * 1024
    assert data.disks[-1]["system_disk"] is True

    array, cache, fast, flash = data.filesystems
    assert (array["used_percent"], array["raid"]) == (75, "2 data, 1 parity")
    assert array["health"] == "disk2 missing"
    assert (cache["used_percent"], cache["raid"], cache["disk"]) == (
        95,
        "2 drives",
        None,
    )
    assert (fast["used_percent"], fast["disk"]) == (40, "sdd")
    assert flash["mountpoint"] == "/boot"

    plex, old = data.containers
    assert (plex.state, plex.ports, plex.project) == ("running", [32400], "media")
    assert (plex.image_id, plex.version) == ("sha256:abc", "1.41")
    assert plex.macs == ["02:42:c0:a8:01:32"]
    assert (old.running, old.image_id) == (False, None)
    assert data.updates == [
        {"package": "plex", "installed": "1.41", "latest": "new image"}
    ]
    assert [(g.guest_id, g.state) for g in data.guests] == [
        ("vm-11-22", "running"),
        ("vm-33-44", "stopped"),
    ]

    assert all(q.startswith("query") for q in asked)
    assert not any("smartStatus" in q or "temp" in q for q in asked)
    assert all(call[3]["x-api-key"] == "secret" for call in aioclient_mock.mock_calls)
    # The scan of the interfaces is not repeated at every poll.
    asked.clear()
    assert (await adapter.async_get_data()).mac == "00:11:22:33:44:55"
    assert not any("networkInterfaces" in q for q in asked)


async def test_parts_missing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Docker and VMs switched off, an unknown field: the rest still works."""
    _mock(aioclient_mock, {"info": INFO, "array": ARRAY})
    data = await create_connection_adapter(hass, UNRAID).async_get_data()
    assert data.disks
    assert (data.containers, data.docker_hosts, data.guests) == ([], [], [])
    assert (data.shares, data.updates, data.mac) == ([], [], None)


@pytest.mark.parametrize(
    ("answers", "error", "match"),
    [
        ({"info": "UNAUTHENTICATED"}, AdapterAuthError, "rejected"),
        ({"info": INFO, "array": "FORBIDDEN"}, AdapterAuthError, "Viewer"),
        ({"info": {}}, AdapterError, "does not look like"),
        ({}, AdapterError, "not available"),
    ],
)
async def test_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answers, error, match
) -> None:
    """The reason is told."""
    _mock(aioclient_mock, answers)
    with pytest.raises(error, match=match):
        await create_connection_adapter(hass, UNRAID).async_get_data()


@pytest.mark.parametrize(
    ("status", "error", "match"),
    [
        (401, AdapterAuthError, "rejected"),
        (404, AdapterError, "7.2"),
        (502, AdapterError, "502"),
    ],
)
async def test_http_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status, error, match
) -> None:
    """HTTP errors, too."""
    aioclient_mock.post(URL, status=status)
    with pytest.raises(error, match=match):
        await create_connection_adapter(hass, UNRAID).async_get_data()


async def test_redirect_to_certificate_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The key follows to myunraid.net, and nowhere else."""
    target = "https://192-168-1-40.0123abcd.myunraid.net/graphql"
    aioclient_mock.post(URL, status=302, headers={"Location": target})
    _mock(aioclient_mock, ANSWERS, target)
    data = await create_connection_adapter(hass, UNRAID).async_get_data()
    assert data.host == "192.168.1.40"
    assert data.mac == "00:11:22:33:44:55"


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/graphql",
        "https://evilmyunraid.net/graphql",
        "http://x.myunraid.net/graphql",
        "http://192.168.1.40/graphql",
        "https://192.168.1.40/login",
    ],
)
async def test_other_redirects_refused(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, target
) -> None:
    """Another host, a step down to http, or the login page of an old version."""
    aioclient_mock.post(URL, status=302, headers={"Location": target})
    with pytest.raises(AdapterError):
        await create_connection_adapter(hass, UNRAID).async_get_data()
    assert aioclient_mock.call_count == 1


DOCKER = {"id": "dk1", "adapter": "docker", "url": "192.168.1.40:2375"}


async def _inventory(
    hass: HomeAssistant, connections: list[dict[str, Any]]
) -> tuple[Any, dict[str, Any], set]:
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": connections})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    return inv, {c.name: c for c in inv.cis.values()}, rels


async def test_inventory(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """What it becomes in HomeCMDB."""
    answers = copy.deepcopy(ANSWERS)
    answers["array"]["disks"][0]["status"] = "DISK_DSBL"
    answers["me"]["roles"] = ["ADMIN"]
    _mock(aioclient_mock, answers)
    inv, by_name, rels = await _inventory(hass, [UNRAID])

    nas = by_name["Tower"]
    assert (nas.model, nas.firmware) == ("B450M", "7.2.4")
    assert (by_name["Windows"].ci_id, "runs_on", nas.ci_id) in rels
    assert (by_name["media (Tower)"].ci_id, "runs_on", nas.ci_id) in rels
    assert (by_name["Array (array, Tower)"].ci_id, "part_of", nas.ci_id) in rels
    drive = by_name["CT500MX500 (sdd, Tower)"]
    assert (by_name["fast (Tower)"].ci_id, "part_of", drive.ci_id) in rels
    engine = by_name["Docker (Tower)"]
    assert (engine.ci_id, "runs_on", nas.ci_id) in rels
    assert (by_name["plex"].ci_id, "runs_on", engine.ci_id) in rels

    inv.problems.async_evaluate()
    problems = [p for p in inv.problems.problems.values() if p.severity != "info"]
    names = {p.details.get("name") for p in problems if p.rule == "storage_problem"}
    assert names == {
        "Array: disk1 disabled, disk2 missing",
        "SMART: DISABLED",
        "cache: 95%",
    }
    rules = {p.rule for p in inv.problems.problems.values()}
    assert "connection_privileges" in rules


async def test_docker_connection_wins(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The same containers over Docker are not listed twice."""
    _mock(aioclient_mock, ANSWERS)
    _, by_name, _ = await _inventory(hass, [UNRAID, DOCKER])
    assert "plex" not in by_name
    assert "Windows" in by_name


def test_small_parsers() -> None:
    """Drive ids, rights, an array that is stopped or not used."""
    assert split_drive_id("s:Ultra_Fit") == ("Ultra Fit", None)
    assert split_drive_id(None) == (None, None)
    assert excess_rights(
        {
            "roles": ["GUEST"],
            "permissions": [
                {"resource": "DOCKER", "actions": ["READ_ANY", "UPDATE_ANY"]},
                {"resource": "info", "actions": ["read:any"]},
            ],
        }
    ) == ["DOCKER:UPDATE_ANY"]
    assert excess_rights({"roles": ["CONNECT"]}) == ["CONNECT"]
    assert excess_rights(None) == []
    stopped = {"state": "STOPPED", "disks": [_drive("disk1", "sdb", "X_1234567")]}
    (fs,) = parse_filesystems(stopped)
    assert (fs["size"], fs["used_percent"], fs["health"]) == (None, None, None)
    stopped["state"] = "TOO_MANY_MISSING_DISKS"
    assert parse_filesystems(stopped)[0]["health"] == "too many missing disks"
    assert parse_filesystems({"disks": [{"status": "DISK_NP"}]}) == []
    assert parse_disks({"boot": None}) == []
