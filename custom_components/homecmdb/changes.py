"""Change history per CI: when IP, MAC, firmware, room, relations... changed.

After every rebuild the lasting fields of each CI are compared with the last
known values. Volatile data (online, signal, battery, last seen, Zigbee
routes, IPv6 privacy addresses) is never tracked. To keep out noise:

- a value that is only missing (offline device, router not polled yet) is
  not a change; the last known value is kept;
- a new value must hold for STABLE_MINUTES before it is logged, so a phone
  that roams for a minute or a restart that briefly lacks data leaves no
  trace. Values entered by hand are logged at once.

The last known values and the log live in their own file, written at most
once a minute and only when something was logged.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN, SOURCE_MANUAL, SOURCE_MESH
from .models import ConfigurationItem, Relationship

STORAGE_KEY = f"{DOMAIN}.changes"
STORAGE_VERSION = 1
SAVE_DELAY = 60
MAX_ENTRIES = 3000
STABLE_MINUTES = 10
EXISTS = "exists"  # pseudo field: the CI was added (True) or is gone (False)

# Field -> where its value comes from in the CI (and its source key).
_FIELDS: tuple[tuple[str, str], ...] = (
    ("name", "name"),
    ("ci_class", "ci_class"),
    ("manufacturer", "manufacturer"),
    ("model", "model"),
    ("firmware", "firmware"),
    ("hardware_version", "hardware_version"),
    ("serial_number", "serial_number"),
    ("area", "area"),
    ("floor", "floor"),
    ("hostname", "hostname"),
    ("connection", "connection_type"),
    ("access_point", "access_point"),
    ("wifi_network", "wifi_network"),
    ("switch_port", "switch_port"),
)
_ATTR = dict(_FIELDS)


def snapshot(ci: ConfigurationItem, relations: list[str]) -> dict[str, Any]:
    """Lasting values of a CI; empty values are left out."""
    values: dict[str, Any] = {name: getattr(ci, attr) for name, attr in _FIELDS}
    values["labels"] = sorted(ci.labels)
    # IPv4 only: IPv6 addresses rotate (privacy extensions).
    values["ip"] = sorted(ip for ip in ci.ip_addresses if "." in ip and ":" not in ip)
    values["mac"] = sorted({i.address for i in ci.interfaces if i.kind == "mac"})
    values["relations"] = relations
    if ci.wan.get("ipv4"):
        values["wan_ip"] = ci.wan["ipv4"]
    values["present"] = ci.present_in_ha
    values[EXISTS] = True
    return {k: v for k, v in values.items() if v not in (None, "", [])}


def relation_keys(relationships: list[Relationship]) -> dict[str, list[str]]:
    """Outgoing relations per CI as "type|to_ci" (Zigbee routes left out)."""
    out: dict[str, set[str]] = {}
    for rel in relationships:
        if rel.source != SOURCE_MESH:
            out.setdefault(rel.from_ci, set()).add(f"{rel.type}|{rel.to_ci}")
    return {ci_id: sorted(keys) for ci_id, keys in out.items()}


class ChangeLog:
    """Logs lasting changes of CIs."""

    def __init__(self, hass: HomeAssistant, days: int) -> None:
        """Initialise; days = 0 keeps no change history."""
        self.hass = hass
        self.days = days
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.entries: list[dict[str, Any]] = []
        self._known: dict[str, dict[str, Any]] = {}  # CI id -> last known values
        self._has_baseline = False  # first run only records the baseline
        # CI id -> field -> (new value, first seen); not saved.
        self._pending: dict[str, dict[str, tuple[Any, datetime]]] = {}

    @property
    def enabled(self) -> bool:
        """Whether changes are kept."""
        return self.days > 0

    async def async_setup(self) -> None:
        """Load the log (or drop it when the history is switched off)."""
        stored = await self._store.async_load() or {}
        if not self.enabled:
            if stored:
                await self._store.async_remove()
            return
        self.entries = stored.get("entries", [])
        self._known = stored.get("known", {})
        self._has_baseline = "known" in stored

    async def async_flush(self) -> None:
        """Write pending changes now."""
        if self.enabled and self._has_baseline:
            await self._store.async_save(self._data())

    @callback
    def async_update(
        self,
        cis: dict[str, ConfigurationItem],
        relationships: list[Relationship],
        now: datetime,
    ) -> None:
        """Compare the CIs with the last known values and log what changed."""
        if not self.enabled:
            return
        first_run = not self._has_baseline
        self._has_baseline = True
        relations = relation_keys(relationships)
        changed = False
        stamp = now.isoformat()
        for ci_id, ci in cis.items():
            current = snapshot(ci, relations.get(ci_id, []))
            known = self._known.get(ci_id)
            if known is None:
                if first_run or self._confirmed(
                    ci_id, EXISTS, False, True, now, ci.manual
                ):
                    self._known[ci_id] = current
                    if not first_run:
                        self._log(stamp, ci_id, ci.name, EXISTS, False, True, ci.manual)
                    changed = True
                continue
            for field, value in current.items():
                old = known.get(field)
                manual = ci.sources.get(_ATTR.get(field, field)) == SOURCE_MANUAL
                if self._confirmed(ci_id, field, old, value, now, manual):
                    known[field] = value
                    self._log(stamp, ci_id, ci.name, field, old, value, manual)
                    changed = True
        for ci_id in list(self._known):
            if ci_id in cis:
                continue
            if self._confirmed(ci_id, EXISTS, True, False, now, False):
                known = self._known.pop(ci_id)
                self._pending.pop(ci_id, None)
                name = known.get("name", ci_id)
                self._log(stamp, ci_id, name, EXISTS, True, False, False)
                changed = True
        if changed or first_run:
            self._prune(now)
            self._store.async_delay_save(self._data, SAVE_DELAY)

    def _confirmed(
        self, ci_id: str, field: str, old: Any, new: Any, now: datetime, manual: bool
    ) -> bool:
        """Whether a new value has held long enough to be logged."""
        pending = self._pending.setdefault(ci_id, {})
        if old == new:
            pending.pop(field, None)
            return False
        if manual:
            pending.pop(field, None)
            return True
        seen = pending.get(field)
        if seen is None or seen[0] != new:
            pending[field] = (new, now)
            return False
        if now - seen[1] < timedelta(minutes=STABLE_MINUTES):
            return False
        del pending[field]
        return True

    def _log(
        self,
        stamp: str,
        ci_id: str,
        name: str,
        field: str,
        old: Any,
        new: Any,
        manual: bool,
    ) -> None:
        entry = {
            "ts": stamp,
            "ci_id": ci_id,
            "name": name,
            "field": field,
            "old": old,
            "new": new,
        }
        if manual:
            entry["manual"] = True
        self.entries.append(entry)

    def _prune(self, now: datetime) -> None:
        cutoff = (now - timedelta(days=self.days)).isoformat()
        self.entries = [e for e in self.entries if e["ts"] >= cutoff][-MAX_ENTRIES:]

    def as_list(
        self, ci_id: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Entries, newest first, optionally for one CI."""
        entries = [e for e in reversed(self.entries) if ci_id in (None, e["ci_id"])]
        return entries[:limit]

    @callback
    def _data(self) -> dict[str, Any]:
        return {"entries": self.entries, "known": self._known}
