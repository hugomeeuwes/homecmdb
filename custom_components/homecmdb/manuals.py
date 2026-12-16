"""Documents per CI: an uploaded manual or invoice under /config/homecmdb.

Each kind of document has its own folder (manuals, invoices) and its own
override field (manual_file, invoice_file). One file per CI and kind (a new
upload replaces the old one). Upload and download go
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

# Kind of document -> folder under /config/homecmdb. The override field is
# "<kind>_file" and the URL /api/homecmdb/<kind>.
DOC_KINDS: dict[str, str] = {"manual": "manuals", "invoice": "invoices"}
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


def doc_field(kind: str) -> str:
    """Override field that holds the file name of a kind of document."""
    return f"{kind}_file"


def docs_dir(hass: HomeAssistant, kind: str) -> Path:
    """Folder that holds all documents of one kind."""
    return Path(hass.config.path(DOMAIN, DOC_KINDS[kind]))


def manuals_dir(hass: HomeAssistant) -> Path:
    """Folder that holds all manuals."""
    return docs_dir(hass, "manual")


def safe_name(name: str) -> str | None:
    """A plain file name with an allowed extension, or None."""
    name = Path(name.replace("\\", "/")).name.strip()
    stem, dot, ext = name.rpartition(".")
    if not dot or f".{ext.lower()}" not in ALLOWED:
        return None
    stem = re.sub(r"[^A-Za-z0-9 ._\-()]", "_", stem).strip(" .")[:80] or "manual"
    return f"{stem}.{ext.lower()}"


def documents_size(hass: HomeAssistant) -> int:
    """Bytes used by all uploaded documents (runs in the executor)."""
    total = 0
    for kind in DOC_KINDS:
        folder = docs_dir(hass, kind)
        if folder.is_dir():
            total += sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    return total


@callback
def async_remove_document(hass: HomeAssistant, kind: str, ci_id: str) -> None:
    """Delete the folder of one kind of document of a CI (in the background)."""
    if kind not in DOC_KINDS or not _CI_ID.match(ci_id):
        return
    folder = docs_dir(hass, kind) / ci_id

    async def _remove() -> None:
        await hass.async_add_executor_job(shutil.rmtree, folder, True)

    hass.async_create_task(_remove(), f"homecmdb_remove_{kind}")


def _write(folder: Path, name: str, data: bytes) -> None:
    if folder.is_dir():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    (folder / name).write_bytes(data)


def _manager(hass: HomeAssistant) -> InventoryManager | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


class DocumentUploadView(HomeAssistantView):
    """POST /api/homecmdb/<kind>/<ci_id>?name=<file name>: store a document."""

    kind = "manual"

    async def post(self, request: web.Request, ci_id: str) -> web.Response:
        """Store the request body as this kind of document of the CI."""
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
        folder = docs_dir(hass, self.kind) / ci_id
        await hass.async_add_executor_job(_write, folder, name, data)
        manager.async_set_document(ci_id, self.kind, name)
        return self.json({doc_field(self.kind): name})


class DocumentFileView(HomeAssistantView):
    """GET /api/homecmdb/<kind>/<ci_id>/<name>: the stored document."""

    kind = "manual"

    async def get(
        self, request: web.Request, ci_id: str, name: str
    ) -> web.StreamResponse:
        """Serve the file (login or signed link required)."""
        hass = request.app[KEY_HASS]
        if not _CI_ID.match(ci_id) or safe_name(name) != name:
            return self.json_message("Not found", HTTPStatus.NOT_FOUND)
        path = docs_dir(hass, self.kind) / ci_id / name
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


def _views(kind: str) -> tuple[type[HomeAssistantView], type[HomeAssistantView]]:
    base = f"/api/{DOMAIN}/{kind}"
    upload = type(
        f"{kind.title()}UploadView",
        (DocumentUploadView,),
        {"kind": kind, "url": base + "/{ci_id}", "name": f"api:{DOMAIN}:{kind}_upload"},
    )
    file = type(
        f"{kind.title()}FileView",
        (DocumentFileView,),
        {
            "kind": kind,
            "url": base + "/{ci_id}/{name}",
            "name": f"api:{DOMAIN}:{kind}_file",
        },
    )
    return upload, file


@callback
def async_register_views(hass: HomeAssistant) -> None:
    """Register the views once (views cannot be removed again)."""
    if hass.data.get(DATA_VIEWS):
        return
    for kind in DOC_KINDS:
        for view in _views(kind):
            hass.http.register_view(view)
    hass.data[DATA_VIEWS] = True
