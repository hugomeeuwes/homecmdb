"""Tests for the back-up / restore and the weekly report."""

import io
import json
import os
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.backup import (
    REASON_AUTO,
    BackupError,
    backup_dir,
    list_backups,
    read_backup,
)
from custom_components.homecmdb.const import (
    CONF_BACKUP_KEEP,
    CONF_REPORT_DAY,
    DOMAIN,
)
from custom_components.homecmdb.report import (
    EVENT_WEEKLY_REPORT,
    NOTIFICATION_ID,
    build_report,
    render_text,
)


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Let HomeCMDB write its files in a temporary /config."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / ".storage").mkdir()
    return tmp_path


def _store_file(config: Path, key: str, data: dict) -> None:
    (config / ".storage" / key).write_text(
        json.dumps({"version": 1, "minor_version": 1, "key": key, "data": data})
    )


async def _setup(hass: HomeAssistant, **options):
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def test_build_report_and_text() -> None:
    """Counts and sections from changes, history and open problems."""
    now = dt_util.utcnow()
    old = (now - timedelta(days=9)).isoformat()
    recent = (now - timedelta(days=2)).isoformat()
    cis = {"a": SimpleNamespace(name="Lamp"), "b": SimpleNamespace(name="NAS")}
    changes = [
        {"ts": old, "ci_id": "x", "name": "Old", "field": "exists", "new": True},
        {"ts": recent, "ci_id": "a", "name": "Lamp", "field": "exists", "new": True},
        {"ts": recent, "ci_id": "z", "name": "Phone", "field": "exists", "new": False},
        {"ts": recent, "ci_id": "b", "name": "NAS", "field": "ip", "new": ["1"]},
        {"ts": recent, "ci_id": "b", "name": "NAS", "field": "firmware", "new": "2"},
    ]
    problems = [
        {
            "key": "offline:b",
            "rule": "offline",
            "severity": "warning",
            "ci_ids": ["b"],
            "since": recent,
            "status": "open",
        },
        {
            "key": "battery_low:a",
            "rule": "battery_low",
            "severity": "warning",
            "ci_ids": ["a"],
            "since": recent,
            "status": "open",
            "details": {"level": 9},
        },
        {
            "key": "new_device:a",
            "rule": "new_device",
            "severity": "info",
            "ci_ids": ["a"],
            "since": recent,
            "status": "ignored",
        },
        {
            "key": "connect_suggestion:b",
            "rule": "connect_suggestion",
            "severity": "info",
            "ci_ids": ["b"],
            "since": recent,
            "status": "open",
        },
    ]
    history = [
        {"opened": recent, "closed": None},
        {"opened": old, "closed": recent},
        {"opened": old, "closed": old},
    ]
    backups = [{"name": "b.zip", "created": "2026-12-14T03:17:00"}]
    report = build_report(cis, problems, history, changes, backups, now)
    counts = report["counts"]
    assert [n["name"] for n in report["new"]] == ["Lamp"]
    assert [n["name"] for n in report["gone"]] == ["Phone"]
    assert counts["changes"] == 2 and report["changed_cis"] == 1
    assert counts["problems_open"] == 2
    assert counts["problems_opened"] == 1 and counts["problems_closed"] == 1
    assert [p["key"] for p in report["problems"]] == ["offline:b"]
    assert [p["names"] for p in report["batteries"]] == [["Lamp"]]
    assert report["last_backup"]["name"] == "b.zip"

    title, text = render_text(report, "nl")
    assert title == "HomeCMDB weekrapport"
    assert "**Nieuwe apparaten (1):** Lamp" in text
    assert "**Bijna lege batterijen, toner en inkt (1):** Lamp" in text
    assert "Laatste back-up: 2026-12-14 03:17" in text

    quiet = build_report({}, [], [], [], [], now, changes_enabled=True)
    assert "quiet week" in render_text(quiet, "en")[1]
    off = build_report({}, [], [], [], [], now, changes_enabled=False)
    assert "Change history is off" in render_text(off, "en")[1]


def test_read_backup_rejects_bad_files() -> None:
    """Only HomeCMDB back-ups with safe paths are accepted."""

    def make(extra: dict[str, bytes], fmt: int = 1) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format": fmt}))
            zf.writestr("options.json", "{}")
            for name, data in extra.items():
                zf.writestr(name, data)
        return buf.getvalue()

    store = json.dumps({"version": 1, "data": {}}).encode()
    good = read_backup(
        make({"storage/homecmdb.x": store, "files/manuals/a/b.pdf": b""})
    )
    assert list(good["stores"]) == ["homecmdb.x"]
    assert good["files"] == ["files/manuals/a/b.pdf"]
    for bad in (
        b"not a zip",
        make({}, fmt=99),
        make({"storage/core.config_entries": store}),
        make({"files/../../secrets.yaml": b""}),
        make({"files/backups/x.zip": b""}),
        make({"storage/homecmdb.x": b"{broken"}),
    ):
        with pytest.raises(BackupError):
            read_backup(bad)


async def test_backup_and_restore(
    hass: HomeAssistant, config_dir: Path, hass_ws_client
) -> None:
    """A back-up holds stores, settings and documents; restore puts them back."""
    _store_file(config_dir, "homecmdb.report", {"last": {"created": "then"}})
    _store_file(config_dir, "other.integration", {"secret": 1})
    doc = config_dir / DOMAIN / "manuals" / "ci1" / "manual.pdf"
    doc.parent.mkdir(parents=True)
    doc.write_bytes(b"%PDF")
    entry = await _setup(hass, **{CONF_REPORT_DAY: 3})
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": f"{DOMAIN}/backup/create"})
    name = (await client.receive_json())["result"]["name"]
    assert name.endswith("-manual.zip")
    with zipfile.ZipFile(backup_dir(hass) / name) as zf:
        names = set(zf.namelist())
        options = json.loads(zf.read("options.json"))
        manifest = json.loads(zf.read("manifest.json"))
    assert manifest["version"] not in (None, "", "?")
    assert "storage/homecmdb.report" in names
    assert "storage/other.integration" not in names
    assert "files/manuals/ci1/manual.pdf" in names
    assert options == {CONF_REPORT_DAY: 3}

    # Things change after the back-up...
    doc.unlink()
    (config_dir / DOMAIN / "invoices" / "ci1").mkdir(parents=True)
    (config_dir / DOMAIN / "invoices" / "ci1" / "new.pdf").write_bytes(b"x")
    hass.config_entries.async_update_entry(entry, options={CONF_REPORT_DAY: 5})
    await hass.async_block_till_done()
    entry.runtime_data.report.last = {"created": "now"}

    await client.send_json_auto_id({"type": f"{DOMAIN}/backup/restore", "name": name})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert entry.options == {CONF_REPORT_DAY: 3}
    assert entry.runtime_data.report.last == {"created": "then"}
    assert doc.read_bytes() == b"%PDF"
    assert not (config_dir / DOMAIN / "invoices").exists()
    # The state before the restore was saved first.
    reasons = [b["reason"] for b in list_backups(hass)]
    assert "before-restore" in reasons

    await client.send_json_auto_id({"type": f"{DOMAIN}/backups"})
    result = (await client.receive_json())["result"]
    assert result["keep"] == 8 and len(result["backups"]) == 2

    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/backup/restore", "name": "../../x.zip"}
    )
    assert not (await client.receive_json())["success"]


async def test_scheduled_backup_and_prune(
    hass: HomeAssistant, config_dir: Path
) -> None:
    """An automatic back-up only when due; only the newest N are kept."""
    entry = await _setup(hass, **{CONF_BACKUP_KEEP: 2})
    backups = entry.runtime_data.backups
    now = dt_util.now()
    assert await backups.async_run_scheduled(now)
    assert await backups.async_run_scheduled(now) is None  # not due yet
    folder = backup_dir(hass)
    for day in (20, 21, 22):
        (folder / f"homecmdb-202601{day}-031700-auto.zip").write_bytes(b"")
    await backups.async_create()
    kept = list_backups(hass)
    assert {b["reason"] for b in kept} == {REASON_AUTO, "manual"}
    assert all(b["created"] > "2026-02" for b in kept)
    assert await backups.async_run_scheduled(now + timedelta(days=8))


async def test_upload_and_download(
    hass: HomeAssistant, config_dir: Path, hass_client
) -> None:
    """Uploaded back-ups are checked; downloads need a valid name."""
    entry = await _setup(hass)
    name = await entry.runtime_data.backups.async_create()
    client = await hass_client()
    resp = await client.get(f"/api/{DOMAIN}/backup/{name}")
    assert resp.status == 200
    data = await resp.read()
    assert (await client.get(f"/api/{DOMAIN}/backup/nope.zip")).status == 404

    resp = await client.post(f"/api/{DOMAIN}/backup", data=b"junk")
    assert resp.status == 400
    resp = await client.post(f"/api/{DOMAIN}/backup", data=data)
    assert resp.status == 200
    assert (await resp.json())["name"].endswith("-upload.zip")


async def test_weekly_report(hass: HomeAssistant, hass_ws_client) -> None:
    """Made on request and on schedule, with event and notification."""
    events = []
    hass.bus.async_listen(EVENT_WEEKLY_REPORT, events.append)
    entry = await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/report/create"})
    result = (await client.receive_json())["result"]
    assert "counts" in result
    await hass.async_block_till_done()
    assert len(events) == 1
    assert hass.states.get(f"persistent_notification.{NOTIFICATION_ID}") is None

    report = entry.runtime_data.report
    monday = dt_util.now()
    monday -= timedelta(days=monday.weekday())
    await report._on_time(monday + timedelta(days=1))  # Tuesday: nothing
    assert len(events) == 1
    await report._on_time(monday)
    await hass.async_block_till_done()
    assert len(events) == 2
    from homeassistant.components import persistent_notification

    notes = persistent_notification._async_get_or_create_notifications(hass)
    assert NOTIFICATION_ID in notes

    await client.send_json_auto_id({"type": f"{DOMAIN}/report"})
    assert (await client.receive_json())["result"]["last"]["created"]


async def test_options_step(hass: HomeAssistant) -> None:
    """The options step stores numbers and switches."""
    entry = await _setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "backup_report"}
    )
    assert flow["step_id"] == "backup_report"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "backup_days": "1",
            "backup_keep": "4",
            "backup_documents": False,
            "report_enabled": True,
            "report_day": "6",
            "report_hour": "19",
            "report_notify": False,
        },
    )
    await hass.async_block_till_done()
    assert entry.options["backup_days"] == 1
    assert entry.options["report_hour"] == 19
    assert entry.options["backup_documents"] is False


async def test_import_in_another_home_assistant(
    hass: HomeAssistant, config_dir: Path, hass_storage, hass_client, hass_ws_client
) -> None:
    """Edits find their device back when it has another id there."""
    dev_reg = dr.async_get(hass)
    integration = MockConfigEntry(domain="demo")
    integration.add_to_hass(hass)
    mac = (dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:0a")

    def devices() -> list[str]:
        return [
            dev_reg.async_get_or_create(
                config_entry_id=integration.entry_id, name=name, **known
            ).id
            for name, known in (
                ("Lamp", {"identifiers": {("demo", "lamp")}}),
                ("Speaker", {"connections": {mac}}),
            )
        ]

    old = devices()
    entry = await _setup(hass)
    manager = entry.runtime_data
    wanted = {}
    for device_id in old:
        ci = next(c for c in manager.cis.values() if c.ha_device_id == device_id)
        manager.async_set_overrides(ci.ci_id, {"notes": f"about {ci.name}"})
        wanted[ci.name] = ci.ci_id
    # Tests keep stores in memory; the back-up reads them from the disk.
    await manager.async_flush()
    for key in [k for k in hass_storage if k.startswith("homecmdb.")]:
        _store_file(config_dir, key, hass_storage[key]["data"])
    data = (backup_dir(hass) / await manager.backups.async_create()).read_bytes()

    # Another installation: no HomeCMDB data, and other ids for the devices.
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    for path in (config_dir / ".storage").glob("homecmdb.*"):
        path.unlink()
        hass_storage.pop(path.name)
    for device_id in old:
        dev_reg.async_remove_device(device_id)
    dev_reg._deleted_devices.clear()  # else Home Assistant gives the ids again
    new = devices()
    assert not set(new) & set(old)
    entry = await _setup(hass)

    client = await hass_client()
    resp = await client.post(f"/api/{DOMAIN}/backup", data=data)
    saved = await resp.json()
    assert resp.status == 200 and saved["created"] and saved["version"]
    ws = await hass_ws_client(hass)
    await ws.send_json_auto_id(
        {"type": f"{DOMAIN}/backup/restore", "name": saved["name"]}
    )
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    cis = entry.runtime_data.cis
    for name, device_id in zip(("Lamp", "Speaker"), new, strict=True):
        ci = cis[wanted[name]]
        assert ci.ha_device_id == device_id and ci.present_in_ha
        assert ci.notes == f"about {name}"
    assert sum(c.name in wanted for c in cis.values()) == 2  # nothing twice


async def test_large_upload(hass: HomeAssistant, config_dir: Path, hass_client) -> None:
    """A back-up with documents can be over Home Assistant's 16 MB."""
    manual = config_dir / DOMAIN / "manuals" / "ci1" / "manual.pdf"
    manual.parent.mkdir(parents=True)
    manual.write_bytes(os.urandom(18 * 1024 * 1024))
    entry = await _setup(hass)
    name = await entry.runtime_data.backups.async_create()
    data = (backup_dir(hass) / name).read_bytes()
    client = await hass_client()
    resp = await client.post(f"/api/{DOMAIN}/backup", data=data)
    assert resp.status == 200
    assert (backup_dir(hass) / (await resp.json())["name"]).read_bytes() == data
    for bad in (b"", b"junk"):
        resp = await client.post(f"/api/{DOMAIN}/backup", data=bad)
        assert resp.status == 400
    assert not list(backup_dir(hass).glob(".*"))  # no half files left
