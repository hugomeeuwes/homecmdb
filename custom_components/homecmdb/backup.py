"""Back-up and restore of everything HomeCMDB keeps.

A back-up is one zip file in /config/homecmdb/backups with:

- every HomeCMDB file in .storage (``homecmdb.*``: overrides, links, manual
  devices, ignores and exceptions, history, changes, CVE cache, report...),
  found by name so a new store is included without code changes;
- the settings of the integration (options: sources, router, connections,
  modules). These hold passwords and API keys, like Home Assistant's own
  .storage does, so treat a downloaded back-up as secret;
- optionally the uploaded documents (manuals, invoices) under
  /config/homecmdb.

Back-ups are made on a schedule (every N days, at night), by hand from the
panel, and just before a restore. The newest N are kept. A restore unloads
the integration, writes the stores back through Home Assistant's Store
helper, puts the documents and settings back and loads it again.

A back-up can also be put back in another Home Assistant. That gives every
device another id, so a back-up notes by which identifiers and addresses its
devices are known, and the restore looks them up again.
"""

from __future__ import annotations

import io
import json
import logging
import re
import shutil
import uuid
import zipfile
from collections.abc import AsyncIterable, Callable
from datetime import datetime, timedelta
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.loader import IntegrationNotFound, async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BACKUP_DAYS,
    CONF_BACKUP_DOCUMENTS,
    CONF_BACKUP_KEEP,
    DEFAULT_BACKUP_DAYS,
    DEFAULT_BACKUP_KEEP,
    DOMAIN,
)

if TYPE_CHECKING:
    from .inventory import InventoryManager

_LOGGER = logging.getLogger(__name__)

FORMAT = 1
BACKUP_FOLDER = "backups"
NAME_RE = re.compile(r"^homecmdb-(\d{8}-\d{6})(?:-([a-z][a-z\-]{0,20}))?\.zip$")
REASON_AUTO = "auto"
REASON_MANUAL = "manual"
REASON_RESTORE = "before-restore"
REASON_UPLOAD = "upload"
_STORE_PREFIX = f"{DOMAIN}."
_INVENTORY = f"{DOMAIN}.inventory"
MAX_UPLOAD = 500 * 1024 * 1024  # documents can make a back-up large
_CHUNK = 1024 * 1024


class BackupError(Exception):
    """A back-up cannot be made, read or restored."""


def backup_dir(hass: HomeAssistant) -> Path:
    """Folder that holds the back-ups."""
    return Path(hass.config.path(DOMAIN, BACKUP_FOLDER))


def _storage_dir(hass: HomeAssistant) -> Path:
    return Path(hass.config.path(".storage"))


def _is_store(name: str) -> bool:
    # Home Assistant writes "<key>.tmp" / "<key>.bak" files next to a store.
    return (
        name.startswith(_STORE_PREFIX)
        and "/" not in name
        and not name.endswith((".tmp", ".bak", ".old"))
    )


def new_name(now: datetime, reason: str) -> str:
    """File name for a new back-up, e.g. homecmdb-20261216-031500-auto.zip."""
    return f"homecmdb-{now.strftime('%Y%m%d-%H%M%S')}-{reason}.zip"


def list_backups(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Back-ups on disk, newest first (runs in the executor)."""
    folder = backup_dir(hass)
    if not folder.is_dir():
        return []
    out = []
    for path in folder.iterdir():
        match = NAME_RE.match(path.name)
        if not match or not path.is_file():
            continue
        created = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
        out.append(
            {
                "name": path.name,
                "size": path.stat().st_size,
                "created": created.isoformat(),
                "reason": match.group(2) or REASON_MANUAL,
            }
        )
    out.sort(key=lambda b: b["name"][9:24], reverse=True)
    return out


def _write_backup(
    hass: HomeAssistant,
    name: str,
    options: dict[str, Any],
    documents: bool,
    meta: dict[str, Any],
) -> int:
    """Write the zip; returns its size."""
    storage = _storage_dir(hass)
    stores = (
        sorted(p.name for p in storage.iterdir() if p.is_file() and _is_store(p.name))
        if storage.is_dir()
        else []
    )
    docs_root = Path(hass.config.path(DOMAIN))
    files: list[Path] = []
    if documents and docs_root.is_dir():
        files = [
            p
            for p in docs_root.rglob("*")
            if p.is_file() and p.relative_to(docs_root).parts[0] != BACKUP_FOLDER
        ]
    folder = backup_dir(hass)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {
        **meta,
        "format": FORMAT,
        "stores": stores,
        "documents": documents,
    }
    tmp = folder / f".{name}.tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=1))
        zf.writestr("options.json", json.dumps(options, indent=1))
        for store in stores:
            zf.write(storage / store, f"storage/{store}")
        for path in files:
            zf.write(path, f"files/{path.relative_to(docs_root).as_posix()}")
    tmp.replace(folder / name)
    return (folder / name).stat().st_size


def _prune(hass: HomeAssistant, keep: int) -> list[str]:
    """Delete all but the newest ``keep`` back-ups; returns what was deleted."""
    removed = []
    for backup in list_backups(hass)[max(keep, 1) :]:
        (backup_dir(hass) / backup["name"]).unlink(missing_ok=True)
        removed.append(backup["name"])
    return removed


def read_backup(source: bytes | Path) -> dict[str, Any]:
    """Check a back-up and return its manifest, options and stores.

    Raises BackupError for anything that is not a HomeCMDB back-up, and for
    paths that would end up outside the HomeCMDB folders.
    """
    try:
        zf = zipfile.ZipFile(
            io.BytesIO(source) if isinstance(source, bytes) else source
        )
        manifest = json.loads(zf.read("manifest.json"))
        options = json.loads(zf.read("options.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as err:
        raise BackupError("Not a HomeCMDB back-up") from err
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise BackupError("Unknown back-up format")
    if not isinstance(options, dict):
        raise BackupError("Settings in the back-up are invalid")
    stores: dict[str, dict[str, Any]] = {}
    files: list[str] = []
    for info in zf.infolist():
        name = info.filename
        if info.is_dir() or name in ("manifest.json", "options.json"):
            continue
        if name.startswith("storage/") and _is_store(name[8:]):
            try:
                content = json.loads(zf.read(name))
            except ValueError as err:
                raise BackupError(f"Damaged file {name}") from err
            if not isinstance(content, dict) or "data" not in content:
                raise BackupError(f"Damaged file {name}")
            stores[name[8:]] = content
        elif name.startswith("files/") and _safe_rel(name[6:]):
            files.append(name)
        else:
            raise BackupError(f"Unexpected file {name}")
    return {
        "manifest": manifest,
        "options": options,
        "stores": stores,
        "files": files,
        "zip": zf,
    }


def _safe_rel(rel: str) -> bool:
    parts = rel.split("/")
    return (
        bool(rel)
        and all(p not in ("", ".", "..") and "\\" not in p for p in parts)
        and (parts[0] != BACKUP_FOLDER)
    )


def _replace_documents(hass: HomeAssistant, content: dict[str, Any]) -> None:
    root = Path(hass.config.path(DOMAIN))
    if root.is_dir():
        for path in root.iterdir():
            if path.name == BACKUP_FOLDER:
                continue
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    zf: zipfile.ZipFile = content["zip"]
    for name in content["files"]:
        target = root / name[6:]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(name))


def _known_devices(manager: InventoryManager) -> dict[str, dict[str, Any]]:
    """How to recognise the devices of the inventory in another installation."""
    hass = manager.hass
    dev_reg = dr.async_get(hass)
    known = {}
    for record in manager.records():
        device_id = record.get("ha_device_id")
        if not device_id or (device := dev_reg.async_get(device_id)) is None:
            continue
        entry = hass.config_entries.async_get_entry(
            getattr(device, "config_entry_id", None) or ""
        )
        known[device_id] = {
            "domain": entry.domain if entry else None,
            "identifiers": sorted(list(i) for i in device.identifiers),
            "connections": sorted(list(c) for c in device.connections),
        }
    return known


def _find_devices(hass: HomeAssistant, content: dict[str, Any]) -> None:
    """Point the records of a back-up from elsewhere to the devices here.

    Only for devices whose id does not exist here, and only when exactly one
    device of the same integration has the same identifier or address.
    """
    known = content["manifest"].get("devices")
    records = content["stores"].get(_INVENTORY, {}).get("data", {}).get("records")
    if not isinstance(known, dict) or not isinstance(records, dict):
        return
    dev_reg = dr.async_get(hass)

    def pairs(value: Any) -> set[tuple[str, str]]:
        return {(str(p[0]), str(p[1])) for p in value or [] if len(p) == 2}

    taken = {r.get("ha_device_id") for r in records.values()}
    for record in records.values():
        device_id = record.get("ha_device_id")
        if not device_id or dev_reg.async_get(device_id) is not None:
            continue
        info = known.get(device_id)
        if not isinstance(info, dict):
            continue
        for match in (
            {"identifiers": pairs(info.get("identifiers"))},
            {"connections": pairs(info.get("connections"))},
        ):
            found = [
                device.id
                for device in dev_reg.async_get_devices(**match)
                if device.id not in taken
                and (
                    entry := hass.config_entries.async_get_entry(device.config_entry_id)
                )
                and entry.domain == info.get("domain")
            ]
            if len(found) == 1:
                record["ha_device_id"] = found[0]
                taken.add(found[0])
                break


class BackupManager:
    """Makes back-ups on a schedule and on request."""

    def __init__(self, hass: HomeAssistant, manager: InventoryManager) -> None:
        """Initialise."""
        self.hass = hass
        self.manager = manager
        options = manager.entry.options
        self.days = int(options.get(CONF_BACKUP_DAYS, DEFAULT_BACKUP_DAYS))
        self.keep = int(options.get(CONF_BACKUP_KEEP, DEFAULT_BACKUP_KEEP))
        self.documents = bool(options.get(CONF_BACKUP_DOCUMENTS, True))
        self.last_error: str | None = None
        self._unsub: Callable[[], None] | None = None

    @callback
    def async_setup(self) -> None:
        """Check every night whether an automatic back-up is due."""
        if self.days > 0:
            self._unsub = async_track_time_change(
                self.hass, self._on_time, hour=3, minute=17, second=0
            )

    @callback
    def async_shutdown(self) -> None:
        """Stop the schedule."""
        if self._unsub:
            self._unsub()
            self._unsub = None

    async def _on_time(self, now: datetime) -> None:
        await self.async_run_scheduled(now)

    async def async_run_scheduled(self, now: datetime) -> str | None:
        """Make an automatic back-up when the last one is old enough."""
        backups = await self.async_list()
        autos = [b for b in backups if b["reason"] == REASON_AUTO]
        if autos:
            last = datetime.fromisoformat(autos[0]["created"])
            # Names use local time; an hour of slack for clock changes.
            if dt_util.as_local(now).replace(tzinfo=None) - last < timedelta(
                days=self.days, hours=-1
            ):
                return None
        try:
            return await self.async_create(REASON_AUTO)
        except Exception as err:  # noqa: BLE001 - logged and shown in the panel
            _LOGGER.warning("Automatic HomeCMDB back-up failed: %s", err)
            self.last_error = str(err)
            return None

    async def async_list(self) -> list[dict[str, Any]]:
        """Back-ups on disk, newest first."""
        return await self.hass.async_add_executor_job(list_backups, self.hass)

    async def async_create(self, reason: str = REASON_MANUAL) -> str:
        """Write everything to disk first, then make a back-up. Returns its name."""
        await _async_flush(self.manager)
        name = new_name(dt_util.now(), reason)
        meta = {
            "created": dt_util.now().isoformat(),
            "version": await _async_version(self.hass),
            "reason": reason,
            "devices": _known_devices(self.manager),
        }
        await self.hass.async_add_executor_job(
            _write_backup,
            self.hass,
            name,
            dict(self.manager.entry.options),
            self.documents,
            meta,
        )
        await self.hass.async_add_executor_job(_prune, self.hass, self.keep)
        self.last_error = None
        return name

    async def async_delete(self, name: str) -> None:
        """Delete one back-up."""
        path = _path(self.hass, name)
        await self.hass.async_add_executor_job(path.unlink)

    async def async_as_dict(self) -> dict[str, Any]:
        """State for the panel."""
        return {
            "days": self.days,
            "keep": self.keep,
            "documents": self.documents,
            "last_error": self.last_error,
            "backups": await self.async_list(),
        }


async def _async_flush(manager: InventoryManager) -> None:
    await manager.async_flush()
    for part in ("problems", "cve", "report"):
        if (obj := getattr(manager, part, None)) is not None:
            await obj.async_flush()


async def _async_version(hass: HomeAssistant) -> str:
    """HomeCMDB's version, from HA's cached manifest (no file I/O in the loop)."""
    try:
        integration = await async_get_integration(hass, DOMAIN)
    except IntegrationNotFound:
        return "?"
    return str(integration.version or "?")


def _path(hass: HomeAssistant, name: str) -> Path:
    if not NAME_RE.match(name):
        raise BackupError("Unknown back-up")
    return backup_dir(hass) / name


async def async_save_upload(
    hass: HomeAssistant, chunks: AsyncIterable[bytes]
) -> dict[str, Any]:
    """Check an uploaded back-up and store it next to the others.

    Written to disk in parts: a back-up with documents can be too large for
    Home Assistant's limit on requests, and for the memory of a small machine.
    Returns its name, and when and by which version it was made.
    """
    folder = backup_dir(hass)
    tmp = folder / f".upload-{uuid.uuid4().hex}.tmp"

    def _append(data: bytes) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        with tmp.open("ab") as file:
            file.write(data)

    def _finish(name: str) -> dict[str, Any]:
        content = read_backup(tmp)
        content["zip"].close()
        tmp.replace(folder / name)
        return content["manifest"]

    size = 0
    try:
        async for chunk in chunks:
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise BackupError("File too large")
            await hass.async_add_executor_job(_append, chunk)
        if not size:
            raise BackupError("File empty")
        name = new_name(dt_util.now(), REASON_UPLOAD)
        manifest = await hass.async_add_executor_job(_finish, name)
    finally:
        await hass.async_add_executor_job(partial(tmp.unlink, missing_ok=True))
    return {
        "name": name,
        "created": manifest.get("created"),
        "version": manifest.get("version"),
    }


async def async_restore(hass: HomeAssistant, entry: ConfigEntry, name: str) -> None:
    """Put everything from a back-up back and reload HomeCMDB.

    A back-up of the current state is made first, so a restore can be
    undone by restoring that one.
    """
    path = _path(hass, name)
    content = await hass.async_add_executor_job(read_backup, path)
    try:
        await _async_put_back(hass, entry, content)
    finally:
        await hass.async_add_executor_job(content["zip"].close)


async def _async_put_back(
    hass: HomeAssistant, entry: ConfigEntry, content: dict[str, Any]
) -> None:
    manager = entry.runtime_data
    await manager.backups.async_create(REASON_RESTORE)
    if not await hass.config_entries.async_unload(entry.entry_id):
        raise BackupError("HomeCMDB could not be stopped for the restore")
    try:
        _find_devices(hass, content)
        current = await hass.async_add_executor_job(
            lambda: [
                p.name
                for p in _storage_dir(hass).iterdir()
                if p.is_file() and _is_store(p.name)
            ]
        )
        for key in current:
            if key not in content["stores"]:
                await Store(hass, 1, key).async_remove()
        for key, stored in content["stores"].items():
            store: Store[Any] = Store(
                hass,
                int(stored.get("version", 1)),
                key,
                minor_version=int(stored.get("minor_version", 1)),
            )
            await store.async_save(stored["data"])
        if content["manifest"].get("documents"):
            await hass.async_add_executor_job(_replace_documents, hass, content)
        hass.config_entries.async_update_entry(entry, options=content["options"])
    finally:
        await hass.config_entries.async_setup(entry.entry_id)


DATA_VIEWS = f"{DOMAIN}_backup_views"


class BackupUploadView(HomeAssistantView):
    """POST /api/homecmdb/backup: store an uploaded back-up (admin)."""

    url = f"/api/{DOMAIN}/backup"
    name = f"api:{DOMAIN}:backup_upload"

    async def post(self, request: web.Request) -> web.Response:
        """Check the body and keep it as a back-up; nothing is restored yet."""
        hass = request.app[KEY_HASS]
        if not request[KEY_HASS_USER].is_admin:
            return self.json_message("Admin only", HTTPStatus.FORBIDDEN)
        if (request.content_length or 0) > MAX_UPLOAD:
            return self.json_message(
                "File too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            )
        try:
            saved = await async_save_upload(hass, request.content.iter_chunked(_CHUNK))
        except BackupError as err:
            return self.json_message(str(err), HTTPStatus.BAD_REQUEST)
        return self.json(saved)


class BackupFileView(HomeAssistantView):
    """GET /api/homecmdb/backup/<name>: download a back-up."""

    url = f"/api/{DOMAIN}/backup/{{name}}"
    name = f"api:{DOMAIN}:backup_file"

    async def get(self, request: web.Request, name: str) -> web.StreamResponse:
        """Serve the zip (login or signed link required)."""
        hass = request.app[KEY_HASS]
        user = request.get(KEY_HASS_USER)
        if user is not None and not user.is_admin:
            return self.json_message("Admin only", HTTPStatus.FORBIDDEN)
        try:
            path = _path(hass, name)
        except BackupError:
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        if not await hass.async_add_executor_job(path.is_file):
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        return web.FileResponse(
            path,
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": f'attachment; filename="{name}"',
            },
        )


@callback
def async_register_views(hass: HomeAssistant) -> None:
    """Register the views once (views cannot be removed again)."""
    if hass.data.get(DATA_VIEWS):
        return
    hass.http.register_view(BackupUploadView)
    hass.http.register_view(BackupFileView)
    hass.data[DATA_VIEWS] = True
