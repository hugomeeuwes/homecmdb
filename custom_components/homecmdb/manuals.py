"""Manuals per CI: a small uploaded file under /config/homecmdb/manuals.

One file per CI (a new upload replaces the old one). Upload and download go
through Home Assistant's HTTP API with the user's login; the panel opens a
file with a signed link (auth/sign_path), so no file is public.
"""

from __future__ import annotations

import re
import shutil
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN

if TYPE_CHECKING:
    from .inventory import InventoryManager

URL_BASE = f"/api/{DOMAIN}/manual"
MAX_SIZE = 15 * 1024 * 1024  # Home Assistant refuses requests over 16 MB
ALLOWED = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
}
DATA_VIEWS = f"{DOMAIN}_manual_views"
_CI_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def manuals_dir(hass: HomeAssistant) -> Path:
    """Folder that holds all manuals."""
    return Path(hass.config.path(DOMAIN, "manuals"))


def safe_name(name: str) -> str | None:
    """A plain file name with an allowed extension, or None."""
    name = Path(name.replace("\\", "/")).name.strip()
    stem, dot, ext = name.rpartition(".")
    if not dot or f".{ext.lower()}" not in ALLOWED:
        return None
    stem = re.sub(r"[^A-Za-z0-9 ._\-()]", "_", stem).strip(" .")[:80] or "manual"
    return f"{stem}.{ext.lower()}"


def manuals_size(hass: HomeAssistant) -> int:
    """Bytes used by all manuals (runs in the executor)."""
    folder = manuals_dir(hass)
    if not folder.is_dir():
        return 0
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


@callback
def async_remove_manual(hass: HomeAssistant, ci_id: str) -> None:
    """Delete the manual folder of a CI (in the background)."""
    if not _CI_ID.match(ci_id):
        return
    folder = manuals_dir(hass) / ci_id

    async def _remove() -> None:
        await hass.async_add_executor_job(shutil.rmtree, folder, True)

    hass.async_create_task(_remove(), "homecmdb_remove_manual")


def _write(folder: Path, name: str, data: bytes) -> None:
    if folder.is_dir():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / name).write_bytes(data)


def _manager(hass: HomeAssistant) -> InventoryManager | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


class ManualUploadView(HomeAssistantView):
    """POST /api/homecmdb/manual/<ci_id>?name=<file name>: store a manual."""

    url = URL_BASE + "/{ci_id}"
    name = f"api:{DOMAIN}:manual_upload"

    async def post(self, request: web.Request, ci_id: str) -> web.Response:
        """Store the request body as the manual of the CI."""
        hass = request.app[KEY_HASS]
        if not request[KEY_HASS_USER].is_admin:
            return self.json_message("Admin only", HTTPStatus.FORBIDDEN)
        manager = _manager(hass)
        if manager is None or ci_id not in manager.cis or not _CI_ID.match(ci_id):
            return self.json_message("Unknown item", HTTPStatus.NOT_FOUND)
        name = safe_name(request.query.get("name", ""))
        if name is None:
            return self.json_message(
                "Use a PDF, image or text file", HTTPStatus.BAD_REQUEST
            )
        if (request.content_length or 0) > MAX_SIZE:
            return self.json_message(
                "File too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            )
        data = await request.read()
        if not data or len(data) > MAX_SIZE:
            return self.json_message("File empty or too large", HTTPStatus.BAD_REQUEST)
        await hass.async_add_executor_job(_write, manuals_dir(hass) / ci_id, name, data)
        manager.async_set_manual_file(ci_id, name)
        return self.json({"manual_file": name})


class ManualFileView(HomeAssistantView):
    """GET /api/homecmdb/manual/<ci_id>/<name>: the stored manual."""

    url = URL_BASE + "/{ci_id}/{name}"
    name = f"api:{DOMAIN}:manual_file"

    async def get(
        self, request: web.Request, ci_id: str, name: str
    ) -> web.StreamResponse:
        """Serve the file (login or signed link required)."""
        hass = request.app[KEY_HASS]
        if not _CI_ID.match(ci_id) or safe_name(name) != name:
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        path = manuals_dir(hass) / ci_id / name
        if not await hass.async_add_executor_job(path.is_file):
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        ext = path.suffix.lower()
        return web.FileResponse(
            path,
            headers={
                "Content-Type": ALLOWED[ext],
                "Content-Disposition": f'inline; filename="{name}"',
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
            },
        )


@callback
def async_register_views(hass: HomeAssistant) -> None:
    """Register the views once (views cannot be removed again)."""
    if hass.data.get(DATA_VIEWS):
        return
    hass.http.register_view(ManualUploadView)
    hass.http.register_view(ManualFileView)
    hass.data[DATA_VIEWS] = True
