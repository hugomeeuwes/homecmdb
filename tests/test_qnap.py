"""Tests for the QNAP connection."""

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.adapters.qnap import (
    newer_version,
    parse_size,
    parse_version,
    parse_xml,
)
from custom_components.homecmdb.connections import create_connection_adapter
from custom_components.homecmdb.const import DOMAIN

QNAP = {
    "id": "qn1",
    "adapter": "qnap",
    "url": "192.168.1.50",
    "username": "homecmdb",
    "password": "gehéim",
    "verify_ssl": False,
}
BASE = "https://192.168.1.50/cgi-bin"


def _doc(content: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<QDocRoot version="1.0">{content}</QDocRoot>'
    )


def _drive(number: str, model: str, health: str, ssd: str = "0") -> str:
    return (
        f"<entry><HDNo>{number}</HDNo><Model><![CDATA[{model}]]></Model>"
        f"<Serial>S-{number}</Serial><Capacity>3.64 TB</Capacity>"
        f"<Health>{health}</Health><Temperature><oC>30</oC></Temperature>"
        f"<hd_is_ssd>{ssd}</hd_is_ssd></entry>"
    )


ANSWERS = {
    "authLogin.cgi": "<authPassed><![CDATA[1]]></authPassed>"
    "<authSid><![CDATA[sid1]]></authSid><isAdmin><![CDATA[0]]></isAdmin>",
    "authLogout.cgi": "<authPassed>1</authPassed>",
    "management/manaRequest.cgi": """
      <authPassed>1</authPassed>
      <func><ownContent><root>
        <server_name>nas</server_name><serial_number>Q123</serial_number>
        <nic_cnt>2</nic_cnt>
        <eth_ip1>10.0.0.5</eth_ip1><eth_mac1>00:08:9B:00:00:01</eth_mac1>
        <eth_ip2>192.168.1.50</eth_ip2><eth_mac2>00:08:9B:00:00:02</eth_mac2>
      </root></ownContent></func>
      <model><displayModelName>TS-453D</displayModelName></model>
      <firmware><version>5.1.0</version><number>2418</number>
        <build>20230601</build></firmware>""",
    "management/chartReq.cgi": """
      <volumeList>
        <volume><volumeValue>1</volumeValue><volumeLabel>DataVol1</volumeLabel></volume>
        <volume><volumeValue>2</volumeValue></volume>
      </volumeList>
      <volumeUseList>
        <volumeUse><volumeValue>1</volumeValue>
          <total_size>1000</total_size><free_size>30</free_size>
          <folder_element><sharename>Multimedia</sharename>
            <used_size>5</used_size></folder_element>
          <folder_element><used_size>5</used_size></folder_element>
        </volumeUse>
        <volumeUse><volumeValue>2</volumeValue>
          <total_size>1000</total_size><free_size>900</free_size></volumeUse>
        <volumeUse><volumeValue>99</volumeValue>
          <total_size>1</total_size><free_size>0</free_size></volumeUse>
      </volumeUseList>""",
    "disk/qsmart.cgi": "<Disk_Info>"
    + _drive("1", "WD40EFRX", "OK")
    + _drive("2", "WD40EFRX", "Abnormal")
    + _drive("3", "Samsung SSD 870", "--", "1")
    + "<entry><HDNo>4</HDNo><Model></Model></entry></Disk_Info>",
    "disk/disk_manage.cgi": """<Volume_Info>
        <row><vol_label>DataVol1</vol_label><vol_status>-7</vol_status></row>
        <row><vol_label>Volume 2</vol_label><vol_status>-5</vol_status></row>
      </Volume_Info>""",
    "sys/sysRequest.cgi": "<func><ownContent><newVersion>"
    "<![CDATA[5.1.1.2491 Build 20230815]]></newVersion></ownContent></func>",
}


def _mock(
    aioclient_mock: AiohttpClientMocker, changes: dict[str, str | int] | None = None
) -> list[tuple[str, str, Any]]:
    """Answer the calls; returns (method, path, body) of each."""
    calls: list[tuple[str, str, Any]] = []

    for path, content in {**ANSWERS, **(changes or {})}.items():

        async def answer(method, url, data, path=path, content=content):
            calls.append((method.upper(), path, data))
            assert path == "authLogin.cgi" or url.query["sid"] == "sid1"
            if isinstance(content, int):
                return AiohttpClientMockResponse(method, url, status=content)
            return AiohttpClientMockResponse(method, url, text=_doc(content))

        mock = aioclient_mock.post if path == "authLogin.cgi" else aioclient_mock.get
        mock(f"{BASE}/{path}", side_effect=answer)
    return calls


async def test_read(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Everything a System Monitoring account can see."""
    calls = _mock(aioclient_mock)
    adapter = create_connection_adapter(hass, QNAP)
    data = await adapter.async_get_data()

    assert calls[0] == (
        "POST",
        "authLogin.cgi",
        {"user": "homecmdb", "pwd": "Z2Vow6lpbQ=="},
    )
    assert calls[-1][1] == "authLogout.cgi"
    assert (data.name, data.model, data.firmware) == ("nas", "TS-453D", "5.1.0.2418")
    assert (data.serial_number, data.mac) == ("Q123", "00:08:9b:00:00:02")
    assert data.system_update["latest"] == "5.1.1.2491"
    assert data.excess_privileges == []
    assert [(d["device"], d["smart"], d["type"]) for d in data.disks] == [
        ("disk 1", "GOOD", "HDD"),
        ("disk 2", "ABNORMAL", "HDD"),
        ("disk 3", None, "SSD"),
    ]
    assert [(f["label"], f["used_percent"], f["health"]) for f in data.filesystems] == [
        ("DataVol1", 97, None),
        ("Volume 2", 10, "degraded"),
    ]
    assert [(s["name"], s["filesystem"]) for s in data.shares] == [
        ("Multimedia", "DataVol1")
    ]

    # The update server is not asked at every poll.
    calls.clear()
    assert (await adapter.async_get_data()).system_update
    assert "sys/sysRequest.cgi" not in {c[1] for c in calls}


async def test_rights(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Too few rights explain themselves (and log out); parts may be refused."""
    refused = "<authPassed>0</authPassed>"
    calls = _mock(aioclient_mock, {"management/manaRequest.cgi": refused})
    with pytest.raises(AdapterAuthError, match="System Monitoring"):
        await create_connection_adapter(hass, QNAP).async_get_data()
    assert calls[-1][1] == "authLogout.cgi"

    aioclient_mock.clear_requests()
    _mock(
        aioclient_mock,
        {
            "disk/disk_manage.cgi": refused,
            "disk/qsmart.cgi": 500,
            "authLogout.cgi": 500,
        },
    )
    data = await create_connection_adapter(hass, QNAP).async_get_data()
    assert data.disks == []
    assert [f["health"] for f in data.filesystems] == [None, None]


@pytest.mark.parametrize(
    ("version", "expected"), [("5.1.0", ["administrator"]), ("4.5.4", [])]
)
async def test_administrator(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, version, expected
) -> None:
    """Reported where a smaller role exists."""
    login, system = "authLogin.cgi", "management/manaRequest.cgi"
    _mock(
        aioclient_mock,
        {
            login: ANSWERS[login].replace("[CDATA[0]]", "[CDATA[1]]"),
            system: ANSWERS[system].replace("5.1.0", version),
        },
    )
    data = await create_connection_adapter(hass, QNAP).async_get_data()
    assert data.excess_privileges == expected


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        ("<authPassed>0</authPassed><errorValue>-1</errorValue>", "wrong user"),
        ("<authPassed>0</authPassed><errorValue>-4</errorValue>", "expired"),
        ("<authPassed>0</authPassed><need_2sv>1</need_2sv>", "2-step"),
    ],
)
async def test_refused_login(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer, match
) -> None:
    """The reason is told, and nothing else is tried."""
    calls = _mock(aioclient_mock, {"authLogin.cgi": answer})
    with pytest.raises(AdapterAuthError, match=match):
        await create_connection_adapter(hass, QNAP).async_get_data()
    assert len(calls) == 1


@pytest.mark.parametrize(
    "body",
    [
        "<html><br></html>",
        "<html></html>",
        '<!DOCTYPE x [<!ENTITY a "b">]><QDocRoot>&a;</QDocRoot>',
    ],
)
async def test_something_else(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body
) -> None:
    """Another web server at this address."""
    aioclient_mock.post(f"{BASE}/authLogin.cgi", text=body)
    with pytest.raises(AdapterError, match="does not look like"):
        await create_connection_adapter(hass, QNAP).async_get_data()


async def test_inventory(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """What it becomes in HomeCMDB."""
    _mock(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [QNAP]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    by_name = {c.name: c for c in inv.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    nas = by_name["nas"]
    assert (nas.manufacturer, nas.model) == ("QNAP", "TS-453D")
    volume = by_name["DataVol1 (volume 1, nas)"]
    assert (volume.ci_id, "part_of", nas.ci_id) in rels
    assert (by_name["Multimedia (nas)"].ci_id, "runs_on", nas.ci_id) in rels

    inv.problems.async_evaluate()
    problems = [p for p in inv.problems.problems.values() if p.severity != "info"]
    names = {p.details.get("name") for p in problems if p.rule == "storage_problem"}
    assert names == {"DataVol1: 97%", "Volume 2: degraded", "SMART: ABNORMAL"}
    (update,) = [p for p in problems if p.rule == "update_available"]
    assert update.details["latest_version"] == "5.1.1.2491"


def test_small_parsers() -> None:
    """Versions and sizes."""

    def found(version: str):
        return parse_xml(_doc(f"<newVersion>{version}</newVersion>").encode())

    assert newer_version(found("none"), "5.1.0") is None
    assert newer_version(found("error"), "5.1.0") is None
    assert newer_version(found("5.1.0.2418 Build 1"), "5.1.0.2418") is None
    assert newer_version(found("h5.2.0.1 Build 1"), "h5.1.0") == "h5.2.0.1"
    assert newer_version(None, None) is None
    old = parse_xml(_doc("<firmware><version>4.2.6</version></firmware>").encode())
    assert parse_version(old) == "4.2.6"
    assert parse_size("3.64 TB") == int(3.64 * 1024**4)
    assert parse_size("--") is None
