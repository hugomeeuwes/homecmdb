"""Merge suggestions from devices that go online and offline together.

A cloud or app integration often knows no MAC address (a car, a camera, a
television), while the router sees an unnamed device. When the two come
online and go offline at the same moments, day after day, they are most
likely one device. Works for any brand: only times are compared.

The times come from Home Assistant's own history (recorder), read once a day
in small steps. Nothing extra is stored and no device is contacted. For a
Home Assistant device a "connectivity" sensor tells when it is online, or
else when its entities are unavailable. For the network it is the presence
tracker with the same MAC address.

Careful on purpose: a pair is only suggested after enough moments that match
on several days, when it clearly beats every other device on both sides.
Moments at which many devices change at once (a restart, a wifi or internet
failure) do not count. Nothing is ever merged by itself.
"""

from __future__ import annotations

import asyncio
import logging
import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_HOME, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util

from .adapters import normalize_mac
from .const import (
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_HYPERVISOR,
    CLASS_OPERATING_SYSTEM,
    CLASS_SERVICE,
    CLASS_VIRTUAL_MACHINE,
    TRACKER_INTEGRATIONS,
)
from .models import ConfigurationItem, Suggestion

if TYPE_CHECKING:
    from .inventory import InventoryManager

_LOGGER = logging.getLogger(__name__)

REASON_TOGETHER = "online_together"

HISTORY_DAYS = 10
FIRST_RUN_DELAY = timedelta(minutes=20)
RUN_INTERVAL = timedelta(days=1)
_BATCH = 20  # entities per history query
_PAUSE = 1.0  # seconds between queries, so the database can do other work

MATCH_WINDOW = 300  # seconds between the two changes
MIN_MATCHES = 8
MIN_DAYS = 3
MIN_SHARE = 0.5  # of the Home Assistant device's changes
MIN_CORRELATION = 0.4
RUNNER_UP = 0.5  # the next best may have at most this part of the score
_MASS_MIN = 4  # this many devices at once is an outage, not one device
_MASS_SHARE = 0.15

# Not a device with its own place on the network.
_SKIP_CLASSES = {
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_HYPERVISOR,
    CLASS_OPERATING_SYSTEM,
    CLASS_SERVICE,
    CLASS_VIRTUAL_MACHINE,
}
# Entities that change little themselves, so their history is short.
_QUIET_DOMAINS = ("update", "select", "number", "switch", "light", "binary_sensor")

#: (moment, online); None when that is not known.
Timeline = list[tuple[float, bool | None]]


def _edges(line: Timeline) -> list[tuple[float, bool]]:
    """Moments of going online (True) or offline (False)."""
    return [
        (at, bool(new))
        for (_, old), (at, new) in pairwise(line)
        if old is not None and new is not None and old != new
    ]


def _without_mass(lines: dict[str, Timeline]) -> dict[str, list[tuple[float, bool]]]:
    """Changes per device, minus those that many devices had together."""
    edges = {key: _edges(line) for key, line in lines.items()}
    buckets: dict[int, set[str]] = defaultdict(set)
    for key, found in edges.items():
        for at, _ in found:
            buckets[int(at // 60)].add(key)
    limit = max(_MASS_MIN, _MASS_SHARE * len(lines))

    def alone(at: float) -> bool:
        minute = int(at // 60)
        near = buckets[minute] | buckets.get(minute - 1, set())
        return len(near | buckets.get(minute + 1, set())) < limit

    return {key: [e for e in found if alone(e[0])] for key, found in edges.items()}


def _correlation(a: Timeline, b: Timeline, end: float) -> float:
    """Phi coefficient of being online, over the time both are known."""
    if not a or not b:
        return 0.0
    start = max(a[0][0], b[0][0])
    moments = sorted({t for t, _ in (*a, *b) if t > start} | {start, end})
    at_a, at_b = [t for t, _ in a], [t for t, _ in b]
    spent = [[0.0, 0.0], [0.0, 0.0]]
    for here, there in pairwise(moments):
        on_a = a[bisect_right(at_a, here) - 1][1]
        on_b = b[bisect_right(at_b, here) - 1][1]
        if on_a is not None and on_b is not None:
            spent[on_a][on_b] += there - here
    (oo, ob), (ao, ab) = spent
    scale = math.sqrt((oo + ob) * (ao + ab) * (oo + ao) * (ob + ab))
    return (ab * oo - ao * ob) / scale if scale else 0.0


def _matches(
    a: list[tuple[float, bool]], b: list[tuple[float, bool]]
) -> list[tuple[float, float]]:
    """Changes in the same direction at (nearly) the same time, one to one."""
    found: list[tuple[float, float]] = []
    for direction in (True, False):
        left = [t for t, up in a if up is direction]
        right = [t for t, up in b if up is direction]
        i = 0
        for at in left:
            i = max(i, bisect_left(right, at - MATCH_WINDOW))
            if i < len(right) and right[i] <= at + MATCH_WINDOW:
                found.append((at, right[i]))
                i += 1
    return found


def find_pairs(
    ha: dict[str, Timeline], network: dict[str, Timeline], end: float
) -> list[tuple[str, str, int, int]]:
    """(HA item, network item, matching moments, days) for clear pairs."""
    ha_edges, net_edges = _without_mass(ha), _without_mass(network)
    scores: dict[str, dict[str, float]] = defaultdict(dict)
    proof: dict[tuple[str, str], tuple[int, int]] = {}
    for one, line in ha.items():
        if len(ha_edges[one]) < MIN_MATCHES:
            continue
        for two, other in network.items():
            if len(net_edges[two]) < MIN_MATCHES:
                continue
            score = _correlation(line, other, end)
            scores[one][two] = score
            if score < MIN_CORRELATION:
                continue
            # Only changes from when both have history can match.
            start = max(line[0][0], other[0][0])
            mine = [e for e in ha_edges[one] if e[0] >= start]
            same = _matches(mine, net_edges[two])
            days = len({int(at // 86400) for at, _ in same})
            if (
                len(same) >= MIN_MATCHES
                and days >= MIN_DAYS
                and len(same) >= MIN_SHARE * len(mine)
            ):
                proof[one, two] = (len(same), days)
    pairs: list[tuple[str, str, int, int]] = []
    for (one, two), (count, days) in proof.items():
        limit = RUNNER_UP * scores[one][two]
        if any(s > limit for k, s in scores[one].items() if k != two) or any(
            row.get(two, 0.0) > limit for k, row in scores.items() if k != one
        ):
            continue  # not clear which device it is
        pairs.append((one, two, count, days))
    return pairs


class TogetherChecker:
    """Reads the history once a day and keeps the pairs it found."""

    def __init__(self, hass: HomeAssistant, manager: InventoryManager) -> None:
        self.hass = hass
        self.manager = manager
        self.suggestions: list[Suggestion] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._busy = False

    @callback
    def async_setup(self) -> None:
        self._unsubs = [
            async_call_later(self.hass, FIRST_RUN_DELAY, self._on_timer),
            async_track_time_interval(self.hass, self._on_timer, RUN_INTERVAL),
        ]

    @callback
    def async_shutdown(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    async def _on_timer(self, _now: datetime) -> None:
        await self.async_check()

    async def async_check(self) -> None:
        """Look for pairs; without the recorder there is nothing to look at."""
        if self._busy or "recorder" not in self.hass.config.components:
            return
        self._busy = True
        try:
            found = await self._find()
        except Exception:
            _LOGGER.warning("Could not compare online times", exc_info=True)
            return
        finally:
            self._busy = False
        if found != self.suggestions:
            self.suggestions = found
            self.manager.async_rebuild()

    async def _find(self) -> list[Suggestion]:
        network = self._network_entities()
        ha = self._ha_entities() if network else {}
        if not ha:
            return []
        end = dt_util.utcnow()
        start = end - timedelta(days=HISTORY_DAYS)
        rows = await self._history({e for es in network.values() for e in es}, start)
        lines = {
            ci_id: line
            for ci_id, entities in network.items()
            if (line := _presence([rows.get(e, []) for e in entities]))
        }
        # Always (or never) there: nothing to compare with.
        if not any(len(_edges(line)) >= MIN_MATCHES for line in lines.values()):
            return []
        rows = await self._history({e for e, _ in ha.values()}, start)
        known = {
            ci_id: _availability(rows[entity_id], connectivity)
            for ci_id, (entity_id, connectivity) in ha.items()
            if rows.get(entity_id)
        }
        pairs = await self.hass.async_add_executor_job(
            find_pairs, known, lines, end.timestamp()
        )
        return [
            Suggestion(a, b, REASON_TOGETHER, {"count": count, "days": days})
            for a, b, count, days in sorted(pairs)
        ]

    def _network_entities(self) -> dict[str, list[str]]:
        """Presence trackers of the devices that only the network knows."""
        by_mac: dict[str, list[str]] = defaultdict(list)
        for state in self.hass.states.async_all("device_tracker"):
            attrs = state.attributes
            mac = normalize_mac(attrs.get("mac") or attrs.get("mac_address"))
            if mac:
                by_mac[mac].append(state.entity_id)
        result: dict[str, list[str]] = {}
        for ci in self.manager.cis.values():
            if (
                ci.disabled
                or ci.stale
                or ci.upstream
                or ci.connection
                or any(d not in TRACKER_INTEGRATIONS for d in ci.integrations)
            ):
                continue
            entities = [
                e
                for i in ci.interfaces
                if i.kind == "mac" and (mac := normalize_mac(i.address))
                for e in by_mac.get(mac, ())
            ]
            if entities:
                result[ci.ci_id] = sorted(set(entities))
        return result

    def _ha_entities(self) -> dict[str, tuple[str, bool]]:
        """One entity per HA device without an address: (id, connectivity)."""
        ent_reg = er.async_get(self.hass)
        result: dict[str, tuple[str, bool]] = {}
        for ci in self.manager.cis.values():
            if (
                not ci.present_in_ha
                or not ci.ha_device_id
                or ci.disabled
                or ci.connection
                or ci.ci_class in _SKIP_CLASSES
                or any(i.kind in ("mac", "zigbee") for i in ci.interfaces)
            ):
                continue
            quiet: list[tuple[int, str]] = []
            online: list[str] = []
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                for entry in er.async_entries_for_device(ent_reg, device_id):
                    if entry.domain not in _QUIET_DOMAINS:
                        continue
                    device_class = entry.device_class or entry.original_device_class
                    if entry.domain == "binary_sensor" and (
                        device_class == "connectivity"
                    ):
                        online.append(entry.entity_id)
                    else:
                        rank = _QUIET_DOMAINS.index(entry.domain)
                        quiet.append((rank, entry.entity_id))
            if len(online) == 1:
                result[ci.ci_id] = (online[0], True)
            elif quiet:
                result[ci.ci_id] = (min(quiet)[1], False)
        return result

    async def _history(
        self, entity_ids: set[str], start: datetime
    ) -> dict[str, list[Any]]:
        """States per entity since ``start``, a few entities at a time."""
        from homeassistant.components.recorder import get_instance, history

        def read(batch: list[str]) -> dict[str, list[Any]]:
            return history.get_significant_states(
                self.hass,
                start,
                None,
                batch,
                significant_changes_only=False,
                no_attributes=True,
            )

        ids = sorted(entity_ids)
        result: dict[str, list[Any]] = {}
        for i in range(0, len(ids), _BATCH):
            if i:
                await asyncio.sleep(_PAUSE)
            result.update(
                await get_instance(self.hass).async_add_executor_job(
                    read, ids[i : i + _BATCH]
                )
            )
        return result


def _shorten(line: Timeline) -> Timeline:
    """Only the moments at which something changed."""
    return [p for i, p in enumerate(line) if not i or p[1] != line[i - 1][1]]


def _presence(entities: list[list[Any]]) -> Timeline:
    """Home when any of the trackers says so."""
    events = sorted(
        (s.last_updated.timestamp(), n, s.state)
        for n, states in enumerate(entities)
        for s in states
    )
    now: dict[int, bool | None] = {}
    line: Timeline = []
    for at, n, state in events:
        now[n] = (
            None if state in (STATE_UNAVAILABLE, STATE_UNKNOWN) else state == STATE_HOME
        )
        known = [v for v in now.values() if v is not None]
        line.append((at, any(known) if known else None))
    return _shorten(line)


def _availability(states: list[Any], connectivity: bool) -> Timeline:
    """Online by a connectivity sensor, else by being available."""

    def online(state: str) -> bool | None:
        if not connectivity:
            return state != STATE_UNAVAILABLE
        if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        return state == STATE_ON

    return _shorten([(s.last_updated.timestamp(), online(s.state)) for s in states])


def current(
    suggestions: list[Suggestion], cis: dict[str, ConfigurationItem]
) -> list[Suggestion]:
    """The suggestions whose items still exist."""
    return [s for s in suggestions if s.ci_a in cis and s.ci_b in cis]
