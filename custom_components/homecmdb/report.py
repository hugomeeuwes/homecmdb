"""Weekly report: what happened in the home network last week.

Once a week (day and hour in the options) a summary is made from what
HomeCMDB already knows: new and gone devices and other lasting changes
(change history), problems opened and closed (problem history), open
problems, warranties and end of life, low batteries, certificates,
vulnerabilities and the last back-up. It is

- shown in the panel (the last report is kept in its own small file),
- fired as event ``homecmdb_weekly_report`` with the counts (for your own
  automations, e.g. a mobile notification), and
- optionally posted as a Home Assistant notification.

Nothing extra is collected for it; without the change history the new and
gone devices are simply missing from the report.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .changes import EXISTS
from .const import (
    CONF_REPORT_DAY,
    CONF_REPORT_HOUR,
    CONF_REPORT_NOTIFY,
    DEFAULT_REPORT_DAY,
    DEFAULT_REPORT_HOUR,
    DOMAIN,
)

if TYPE_CHECKING:
    from .inventory import InventoryManager

STORAGE_KEY = f"{DOMAIN}.report"
STORAGE_VERSION = 1
EVENT_WEEKLY_REPORT = f"{DOMAIN}_weekly_report"
NOTIFICATION_ID = f"{DOMAIN}_weekly_report"
PERIOD_DAYS = 7
MAX_ITEMS = 50  # per list in the stored report

# Rules shown in their own section of the report.
SECTIONS: dict[str, tuple[str, ...]] = {
    "lifecycle": ("warranty_expiring", "end_of_life"),
    "batteries": ("battery_low", "supply_low"),
    "certificates": ("certificate_expiring",),
    "vulnerabilities": ("vulnerability",),
}
# Not problems: advice, and new devices (the report lists those itself).
_ADVICE = {"connect_suggestion", "new_device"}
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def _problem_order(problem: dict[str, Any]) -> tuple[Any, ...]:
    return (
        -int(problem.get("priority") or 0),
        _SEVERITY_ORDER.get(problem.get("severity"), 3),
        problem.get("since") or "",
    )


def build_report(
    cis: dict[str, Any],
    problems: list[dict[str, Any]],
    history: list[dict[str, Any]],
    changes: list[dict[str, Any]],
    backups: list[dict[str, Any]],
    now: datetime,
    changes_enabled: bool = True,
) -> dict[str, Any]:
    """Summary of the last PERIOD_DAYS days (all inputs as plain data)."""
    start = now - timedelta(days=PERIOD_DAYS)
    since = start.isoformat()

    def names(ci_ids: list[str]) -> list[str]:
        return [cis[c].name for c in ci_ids if c in cis]

    recent = [c for c in changes if c.get("ts", "") >= since]
    new = [
        {"ci_id": c["ci_id"], "name": c["name"], "ts": c["ts"]}
        for c in recent
        if c["field"] == EXISTS and c.get("new") is True
    ]
    gone = [
        {"ci_id": c["ci_id"], "name": c["name"], "ts": c["ts"]}
        for c in recent
        if c["field"] == EXISTS and c.get("new") is False
    ]
    other = [c for c in recent if c["field"] != EXISTS]
    open_problems = sorted(
        (
            {
                "key": p["key"],
                "rule": p["rule"],
                "severity": p["severity"],
                "priority": p.get("priority"),
                "ci_ids": p["ci_ids"],
                "names": names(p["ci_ids"]),
                "since": p["since"],
                "details": p.get("details") or {},
            }
            for p in problems
            if p.get("status", "open") == "open" and p["rule"] not in _ADVICE
        ),
        key=_problem_order,
    )
    sections = {
        name: [p for p in open_problems if p["rule"] in rules][:MAX_ITEMS]
        for name, rules in SECTIONS.items()
    }
    in_section = {r for rules in SECTIONS.values() for r in rules}
    opened = [h for h in history if (h.get("opened") or "") >= since]
    closed = [h for h in history if (h.get("closed") or "") >= since]
    last_backup = backups[0] if backups else None
    report: dict[str, Any] = {
        "created": now.isoformat(),
        "period_start": since,
        "period_end": now.isoformat(),
        "changes_enabled": changes_enabled,
        "total_cis": len(cis),
        "new": new[:MAX_ITEMS],
        "gone": gone[:MAX_ITEMS],
        "changes": len(other),
        "changed_cis": len({c["ci_id"] for c in other}),
        "problems_open": len(open_problems),
        "problems_opened": len(opened),
        "problems_closed": len(closed),
        "problems": [p for p in open_problems if p["rule"] not in in_section][
            :MAX_ITEMS
        ],
        **sections,
        "last_backup": last_backup,
    }
    report["counts"] = {
        "new": len(new),
        "gone": len(gone),
        "changes": len(other),
        "problems_open": len(open_problems),
        "problems_opened": len(opened),
        "problems_closed": len(closed),
        **{name: len(items) for name, items in sections.items()},
    }
    return report


_TEXT = {
    "en": {
        "title": "HomeCMDB weekly report",
        "new": "New devices",
        "gone": "Gone",
        "changes": "{n} changes on {c} items",
        "problems": "Open problems: {n} ({o} new, {x} solved this week)",
        "lifecycle": "Warranty / end of life",
        "batteries": "Low batteries and printer supplies",
        "certificates": "Certificates expiring",
        "vulnerabilities": "Vulnerabilities",
        "backup": "Last back-up: {when}",
        "no_backup": "No back-up yet.",
        "no_changes": "Change history is off, so new and gone devices are not known.",
        "quiet": "A quiet week: nothing new, nothing gone, no open problems.",
        "more": "and {n} more",
        "panel": "Details in the HomeCMDB panel.",
    },
    "nl": {
        "title": "HomeCMDB weekrapport",
        "new": "Nieuwe apparaten",
        "gone": "Verdwenen",
        "changes": "{n} wijzigingen op {c} items",
        "problems": "Open problemen: {n} ({o} nieuw, {x} opgelost deze week)",
        "lifecycle": "Garantie / einde levensduur",
        "batteries": "Bijna lege batterijen, toner en inkt",
        "certificates": "Certificaten die verlopen",
        "vulnerabilities": "Kwetsbaarheden",
        "backup": "Laatste back-up: {when}",
        "no_backup": "Nog geen back-up.",
        "no_changes": "Wijzigingshistorie staat uit, dus nieuwe en verdwenen apparaten zijn niet bekend.",
        "quiet": "Een rustige week: niets nieuw, niets verdwenen, geen open problemen.",
        "more": "en nog {n}",
        "panel": "Details in het HomeCMDB-paneel.",
    },
}


def render_text(report: dict[str, Any], language: str) -> tuple[str, str]:
    """Title and Markdown text for a notification."""
    t = _TEXT["nl" if language.lower().startswith("nl") else "en"]
    counts = report["counts"]
    lines: list[str] = []

    def listing(label: str, items: list[str], total: int) -> None:
        if not total:
            return
        shown = ", ".join(items[:8])
        if total > 8:
            shown += f" {t['more'].format(n=total - 8)}"
        lines.append(f"**{label} ({total}):** {shown}")

    if not report.get("changes_enabled", True):
        lines.append(t["no_changes"])
    listing(t["new"], [n["name"] for n in report["new"]], counts["new"])
    listing(t["gone"], [n["name"] for n in report["gone"]], counts["gone"])
    if counts["changes"]:
        lines.append(t["changes"].format(n=counts["changes"], c=report["changed_cis"]))
    if counts["problems_open"] or counts["problems_opened"]:
        lines.append(
            t["problems"].format(
                n=counts["problems_open"],
                o=counts["problems_opened"],
                x=counts["problems_closed"],
            )
        )
    for section in SECTIONS:
        items = report[section]
        listing(
            t[section],
            [", ".join(p["names"]) or p["key"] for p in items],
            counts[section],
        )
    if not lines or lines == [t["no_changes"]]:
        lines.append(t["quiet"])
    backup = report.get("last_backup")
    lines.append(
        t["backup"].format(when=backup["created"][:16].replace("T", " "))
        if backup
        else t["no_backup"]
    )
    lines.append(t["panel"])
    return t["title"], "\n\n".join(lines)


class WeeklyReport:
    """Makes the weekly report on schedule and on request."""

    def __init__(self, hass: HomeAssistant, manager: InventoryManager) -> None:
        """Initialise."""
        self.hass = hass
        self.manager = manager
        options = manager.entry.options
        self.day = int(options.get(CONF_REPORT_DAY, DEFAULT_REPORT_DAY))
        self.hour = int(options.get(CONF_REPORT_HOUR, DEFAULT_REPORT_HOUR))
        self.notify = bool(options.get(CONF_REPORT_NOTIFY, True))
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.last: dict[str, Any] | None = None
        self._unsub: Callable[[], None] | None = None

    async def async_setup(self) -> None:
        """Load the last report and start the schedule."""
        stored = await self._store.async_load() or {}
        self.last = stored.get("last")
        self._unsub = async_track_time_change(
            self.hass, self._on_time, hour=self.hour, minute=0, second=0
        )

    @callback
    def async_shutdown(self) -> None:
        """Stop the schedule."""
        if self._unsub:
            self._unsub()
            self._unsub = None

    async def async_flush(self) -> None:
        """Nothing pending: the report is saved when it is made."""

    async def _on_time(self, now: datetime) -> None:
        if dt_util.as_local(now).weekday() == self.day:
            await self.async_generate(notify=self.notify)

    async def async_generate(self, notify: bool = False) -> dict[str, Any]:
        """Make the report now, keep it, fire the event, notify if asked."""
        manager = self.manager
        problems = getattr(manager, "problems", None)
        backups = getattr(manager, "backups", None)
        report = build_report(
            manager.cis,
            [p.as_dict() for p in problems.problems.values()] if problems else [],
            problems.history.entries if problems else [],
            manager.changes.entries,
            await backups.async_list() if backups else [],
            dt_util.now(),
            changes_enabled=manager.changes.enabled,
        )
        self.last = report
        await self._store.async_save({"last": report})
        self.hass.bus.async_fire(
            EVENT_WEEKLY_REPORT,
            {"period_start": report["period_start"], **report["counts"]},
        )
        if notify:
            title, text = render_text(report, self.hass.config.language or "en")
            persistent_notification.async_create(
                self.hass, text, title=title, notification_id=NOTIFICATION_ID
            )
        return report
