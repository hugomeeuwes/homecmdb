"""History of problems: when each one opened and closed.

Problems themselves are recalculated on every check; this keeps a small log
of them so you can see what happened while you were away (a device that was
offline for an hour last night, an IP conflict that solved itself). Kept in
its own file, pruned by age and count, written at most once a minute.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_KEY = f"{DOMAIN}.history"
STORAGE_VERSION = 1
SAVE_DELAY = 60
MAX_ENTRIES = 2000


class ProblemHistory:
    """Open/close log of problems."""

    def __init__(self, hass: HomeAssistant, days: int) -> None:
        """Initialise; days = 0 keeps no history."""
        self.hass = hass
        self.days = days
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.entries: list[dict[str, Any]] = []

    @property
    def enabled(self) -> bool:
        """Whether history is kept."""
        return self.days > 0

    async def async_setup(self) -> None:
        """Load the log (or drop it when history is switched off)."""
        stored = await self._store.async_load() or {}
        if not self.enabled:
            if stored:
                await self._store.async_remove()
            return
        self.entries = stored.get("entries", [])

    async def async_flush(self) -> None:
        """Write pending changes now."""
        if self.enabled:
            await self._store.async_save(self._data())

    @callback
    def async_update(self, found: dict[str, dict[str, Any]], now: datetime) -> None:
        """Record new problems and close those that are gone.

        found: problem key -> {"rule", "severity", "ci_ids", "names", "since"}.
        Works from the open entries, so problems that went away while Home
        Assistant was down are closed at the first check after a restart.
        """
        if not self.enabled:
            return
        changed = False
        open_keys: set[str] = set()
        stamp = now.isoformat()
        for entry in self.entries:
            if entry.get("closed"):
                continue
            if entry["key"] in found:
                open_keys.add(entry["key"])
            else:
                entry["closed"] = stamp
                changed = True
        for key, problem in found.items():
            if key in open_keys:
                continue
            self.entries.append({"key": key, **problem, "opened": problem["since"]})
            self.entries[-1].pop("since", None)
            changed = True
        if changed:
            self._prune(now)
            self._store.async_delay_save(self._data, SAVE_DELAY)

    def _prune(self, now: datetime) -> None:
        cutoff = (now - timedelta(days=self.days)).isoformat()
        self.entries = [
            e for e in self.entries if not e.get("closed") or e["closed"] >= cutoff
        ][-MAX_ENTRIES:]

    def as_list(
        self, ci_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Entries, newest first, optionally for one CI."""
        entries = [e for e in self.entries if ci_id is None or ci_id in e["ci_ids"]]
        entries.sort(key=lambda e: e["opened"], reverse=True)
        return entries[:limit]

    @callback
    def _data(self) -> dict[str, Any]:
        return {"entries": self.entries}
