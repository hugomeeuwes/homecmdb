"""Read-only REST API, so other applications can fetch the CMDB.

The API runs on Home Assistant's own web server and uses its own
authentication: send a long-lived access token of an administrator as
``Authorization: Bearer <token>``. Nothing extra to install; switch it off
under the modules ("REST API").

Endpoints (all GET, JSON):

* ``/api/homecmdb/v1``: version, counts and these endpoints.
* ``/api/homecmdb/v1/cis``: all items. ``?since=<ISO time>`` returns only
  items added or changed since then, plus the ids of items that were
  removed; ``full`` tells whether the change history reaches back that far
  (if not, the answer is a full list). ``?class=`` filters on class.
* ``/api/homecmdb/v1/cis/<ci_id>``: one item with its relations.
* ``/api/homecmdb/v1/relationships``: all relations.
* ``/api/homecmdb/v1/changes``: the change history, oldest first.
  ``?since=``, ``?until=``, ``?ci_id=``, ``?limit=`` (default 1000); when
  more entries are left, ``next`` is the ``since`` for the next page.
* ``/api/homecmdb/v1/problems``: open problems.

Changes only count once they have held for 10 minutes (see changes.py), so
an item can appear in ``?since=`` up to 10 minutes after it changed. Poll
with a ``since`` some minutes before the last ``generated`` to be safe.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from http import HTTPStatus
from typing import Any

from aiohttp import web
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .changes import EXISTS, MAX_ENTRIES
from .const import CONF_API_ENABLED, DOMAIN

API_VERSION = 1
BASE = f"/api/{DOMAIN}/v{API_VERSION}"
DATA_API_VIEWS = f"{DOMAIN}_api_views"
DEFAULT_LIMIT = 1000


class ApiError(Exception):
    """A request the API cannot answer."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        """Store the HTTP status and message."""
        super().__init__(message)
        self.status = status


def parse_time(value: str | None, name: str) -> datetime | None:
    """An ISO 8601 time or date; without a time zone it counts as UTC."""
    if not value:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None and (day := dt_util.parse_date(value)) is not None:
        parsed = datetime(day.year, day.month, day.day)
    if parsed is None:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name}: use an ISO 8601 time")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def _ts(value: str | None) -> datetime | None:
    parsed = dt_util.parse_datetime(value) if value else None
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def _relation(rel: Any) -> dict[str, Any]:
    return {
        "from_ci": rel.from_ci,
        "to_ci": rel.to_ci,
        "type": rel.type,
        "source": rel.source,
    }


def history_start(manager: Any, now: datetime) -> datetime | None:
    """From when on the change history is complete; None when it is off."""
    log = manager.changes
    if not log.enabled:
        return None
    start = now - timedelta(days=log.days)
    if len(log.entries) >= MAX_ENTRIES and (oldest := _ts(log.entries[0]["ts"])):
        # Entries were dropped because the log is full.
        start = max(start, oldest)
    return start


def cis_since(
    manager: Any, since: datetime | None, ci_class: str | None, now: datetime
) -> dict[str, Any]:
    """Items (all, or added/changed since a time) plus removed ids."""
    start = history_start(manager, now)
    full = since is None or start is None or since < start
    changed: set[str] = set()
    deleted: list[str] = []
    if not full:
        for entry in manager.changes.entries:
            stamp = _ts(entry["ts"])
            if stamp is None or stamp < since:
                continue
            if entry["field"] == EXISTS and entry["new"] is False:
                if entry["ci_id"] not in manager.cis:
                    deleted.append(entry["ci_id"])
                continue
            changed.add(entry["ci_id"])
    items = []
    for ci in manager.cis.values():
        if ci_class and ci.ci_class != ci_class:
            continue
        if not full and ci.ci_id not in changed:
            first = _ts(ci.first_seen)
            if first is None or first < since:
                continue
        items.append(ci.as_dict())
    ids = {item["ci_id"] for item in items}
    return {
        "generated": now.isoformat(),
        "since": since.isoformat() if since else None,
        "full": full,
        "cis": items,
        "relationships": [
            _relation(r) for r in manager.relationships if r.from_ci in ids
        ],
        "deleted": sorted(set(deleted)),
    }


def changes_page(
    manager: Any,
    since: datetime | None,
    until: datetime | None,
    ci_id: str | None,
    limit: int,
) -> dict[str, Any]:
    """Change entries oldest first; ``next`` when more are left."""
    log = manager.changes
    picked = []
    for entry in log.entries:
        stamp = _ts(entry["ts"])
        if stamp is None:
            continue
        if since and stamp <= since:
            continue
        if until and stamp > until:
            continue
        if ci_id and entry["ci_id"] != ci_id:
            continue
        picked.append(entry)
    page = picked[:limit]
    more = len(picked) > limit
    # Entries of one rebuild share a time stamp; never split them.
    if more and page:
        last = page[-1]["ts"]
        page = [e for e in picked if e["ts"] <= last]
        more = len(picked) > len(page)
    return {
        "enabled": log.enabled,
        "days": log.days,
        "entries": page,
        "next": page[-1]["ts"] if more and page else None,
    }


class _ApiView(HomeAssistantView):
    """Common checks: admin only, HomeCMDB loaded, API switched on."""

    requires_auth = True

    def _manager(self, request: web.Request) -> Any:
        hass: HomeAssistant = request.app[KEY_HASS]
        if not request[KEY_HASS_USER].is_admin:
            raise ApiError(HTTPStatus.FORBIDDEN, "Use a token of an administrator")
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "HomeCMDB is not loaded")
        if not entries[0].options.get(CONF_API_ENABLED, True):
            raise ApiError(HTTPStatus.NOT_FOUND, "The HomeCMDB API is switched off")
        return entries[0].runtime_data

    async def get(self, request: web.Request, **kwargs: str) -> web.Response:
        """Answer with JSON, or with an error message."""
        try:
            manager = self._manager(request)
            return self.json(await self.answer(request, manager, **kwargs))
        except ApiError as err:
            return self.json_message(str(err), err.status)

    async def answer(
        self, request: web.Request, manager: Any, **kwargs: str
    ) -> dict[str, Any]:
        """The answer of this endpoint."""
        raise NotImplementedError


class ApiIndexView(_ApiView):
    """GET /api/homecmdb/v1."""

    url = BASE
    name = f"api:{DOMAIN}:v1"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        integration = await async_get_integration(request.app[KEY_HASS], DOMAIN)
        now = dt_util.utcnow()
        start = history_start(manager, now)
        return {
            "api_version": API_VERSION,
            "homecmdb_version": str(integration.version or ""),
            "generated": now.isoformat(),
            "counts": {
                "cis": len(manager.cis),
                "relationships": len(manager.relationships),
            },
            "history_from": start.isoformat() if start else None,
            "endpoints": [
                f"{BASE}/cis",
                f"{BASE}/cis/{{ci_id}}",
                f"{BASE}/relationships",
                f"{BASE}/changes",
                f"{BASE}/problems",
            ],
        }


class ApiCisView(_ApiView):
    """GET /api/homecmdb/v1/cis[?since=...&class=...]."""

    url = f"{BASE}/cis"
    name = f"api:{DOMAIN}:v1:cis"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        since = parse_time(request.query.get("since"), "since")
        return cis_since(
            manager, since, request.query.get("class") or None, dt_util.utcnow()
        )


class ApiCiView(_ApiView):
    """GET /api/homecmdb/v1/cis/<ci_id>."""

    url = f"{BASE}/cis/{{ci_id}}"
    name = f"api:{DOMAIN}:v1:ci"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        ci = manager.cis.get(kwargs["ci_id"])
        if ci is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "Unknown item")
        return {
            "ci": ci.as_dict(),
            "relationships": [
                _relation(r)
                for r in manager.relationships
                if ci.ci_id in (r.from_ci, r.to_ci)
            ],
            "changes": manager.changes.as_list(ci.ci_id, 200),
        }


class ApiRelationshipsView(_ApiView):
    """GET /api/homecmdb/v1/relationships."""

    url = f"{BASE}/relationships"
    name = f"api:{DOMAIN}:v1:relationships"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        return {"relationships": [_relation(r) for r in manager.relationships]}


class ApiChangesView(_ApiView):
    """GET /api/homecmdb/v1/changes[?since&until&ci_id&limit]."""

    url = f"{BASE}/changes"
    name = f"api:{DOMAIN}:v1:changes"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        try:
            limit = int(request.query.get("limit", DEFAULT_LIMIT))
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "limit: use a number") from None
        return changes_page(
            manager,
            parse_time(request.query.get("since"), "since"),
            parse_time(request.query.get("until"), "until"),
            request.query.get("ci_id") or None,
            max(1, min(limit, MAX_ENTRIES)),
        )


class ApiProblemsView(_ApiView):
    """GET /api/homecmdb/v1/problems."""

    url = f"{BASE}/problems"
    name = f"api:{DOMAIN}:v1:problems"

    async def answer(self, request: web.Request, manager: Any, **kwargs: str):
        problems = getattr(manager, "problems", None)
        items = [p.as_dict() for p in problems.problems.values()] if problems else []
        return {"problems": items}


@callback
def async_register_api(hass: HomeAssistant) -> None:
    """Register the API views once (views cannot be removed again)."""
    if hass.data.get(DATA_API_VIEWS):
        return
    for view in (
        ApiIndexView,
        ApiCisView,
        ApiCiView,
        ApiRelationshipsView,
        ApiChangesView,
        ApiProblemsView,
    ):
        hass.http.register_view(view())
    hass.data[DATA_API_VIEWS] = True
