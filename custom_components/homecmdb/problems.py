"""Rule-based problem detection for HomeCMDB.

Fixed rules look at the inventory and report problems:

* ``offline``: a device that was online is gone (router) or all its
  entities are unavailable (Home Assistant), for longer than a grace period.
* ``new_device``: the router sees a device that is not in Home Assistant and
  that was first seen after problem detection was switched on.
* ``ip_reused``: the router lists one IP address for two devices, of which
  only one has it now (address handed out again, or used by another device
  than the one it is reserved for);
* ``ip_conflict``: one IP address is actively used by more than one device
  (different CIs) for longer than a grace period. Only live evidence counts
  (a non-expired ARP entry, an online lease); a stale lease or an ARP entry
  of a device that left is not a conflict. When the devices look like one
  device (same hostname, a merge suggestion, a random "private" MAC), the
  problem says so, so it can be solved by merging the CIs.
* ``update_available``: a Home Assistant update entity of the CI (firmware,
  app/add-on, operating system) reports a newer version.
* ``battery_low``: a battery entity of the CI (sensor with device class
  battery, in percent) is at or below the threshold (option), or a binary
  battery sensor says "low". Error at or below a quarter of the threshold.
  All batteries (also the full ones) are listed for the panel's overview.
* ``warranty_expiring``: the warranty date of a CI (entered by hand) is
  within the chosen number of days (warning), or passed less than that many
  days ago (info).
* ``end_of_life``: the expected end of life of a CI is near (info) or
  reached (warning).
* ``certificate_expiring``: the TLS certificate of a device's web interface
  (certs.py) expires within the chosen number of days (warning) or has
  expired (error; warning for a self-signed one, which browsers distrust
  anyway).
* ``connect_suggestion`` (info): a device where logging in would tell more
  (a HomeCMDB connection, the router adapter or a Home Assistant
  integration); see suggestions.py. Not counted as an open problem.
* ``connection_privileges`` (info): the login of a connection can do more
  than read.

A problem can be ignored once (until it goes away by itself) or with an
exception for one CI and one rule (optionally until a date). An update can
also be ignored until the next version: the decision lapses as soon as the
offered version changes. All carry a reason. Problems themselves are recalculated, only ignore decisions are stored.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.const import (
    PERCENTAGE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_dhcp, async_get_integrations
from homeassistant.util import dt as dt_util
from homeassistant.util import ulid as ulid_util

from .adapters import NetworkClient
from .address_use import live_ips
from .const import (
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_NETWORK_DEVICE,
    CLASS_UNKNOWN,
    CLASS_VEHICLE,
    CONF_BATTERY_THRESHOLD,
    CONF_CERT_DAYS,
    CONF_CHECK_INTERVAL,
    CONF_CONFLICT_GRACE,
    CONF_CONNECTIONS,
    CONF_HISTORY_DAYS,
    CONF_OFFLINE_GRACE,
    CONF_PROBLEM_EVENTS,
    CONF_PROBLEMS_ENABLED,
    CONF_RULES_DISABLED,
    CONF_SLEEPY_GRACE,
    CONF_WARRANTY_DAYS,
    DEFAULT_BATTERY_THRESHOLD,
    DEFAULT_CERT_DAYS,
    DEFAULT_CONFLICT_GRACE,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_OFFLINE_GRACE,
    DEFAULT_SLEEPY_GRACE,
    DEFAULT_WARRANTY_DAYS,
    DOMAIN,
    SOURCE_GUESS,
    scan_interval,
    transient_days,
)
from .energy import ROLE_UPS, STORAGE_ROLES
from .history import ProblemHistory
from .home_battery import BatteryEntity, is_level, make_key
from .inventory import SIGNAL_INVENTORY_UPDATED, InventoryManager
from .models import ConfigurationItem
from .run_state import RUNNING
from .suggestions import TARGET_HA, discovered_devices, find_suggestions

SIGNAL_PROBLEMS_UPDATED = f"{DOMAIN}_problems_updated"
EVENT_PROBLEM_OPENED = f"{DOMAIN}_problem_opened"

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.problems"
STORAGE_VERSION = 1
SAVE_DELAY = 10

RULE_OFFLINE = "offline"
RULE_NEW_DEVICE = "new_device"
RULE_IP_CONFLICT = "ip_conflict"
RULE_IP_REUSED = "ip_reused"
RULE_UPDATE = "update_available"
RULE_ROUTER_PRIVILEGES = "router_privileges"
RULE_VULNERABILITY = "vulnerability"
RULE_CONNECT = "connect_suggestion"
RULE_CONNECTION_PRIVILEGES = "connection_privileges"
RULE_CONNECTION_FAILED = "connection_failed"
RULE_BATTERY = "battery_low"
RULE_WARRANTY = "warranty_expiring"
RULE_END_OF_LIFE = "end_of_life"
RULE_CERTIFICATE = "certificate_expiring"
RULE_SUPPLY = "supply_low"
RULE_STORAGE = "storage_problem"
RULE_WAN = "internet_down"
#: File systems this full (percent) are a warning, from the second an error.
STORAGE_WARN, STORAGE_ERROR = 90, 95
#: SMART results that mean healthy or unknown (openmediavault, Proxmox VE).
SMART_OK = frozenset({"GOOD", "PASSED", "OK", "UNKNOWN"})
#: SSDs with this share of life left (percent) or less are reported.
WEAROUT_WARN = 10
#: Printer supplies at or below this share (percent) are reported.
SUPPLY_THRESHOLD = 10
#: Rules that are advice, not problems (not counted, not on the card).
ADVICE_RULES = frozenset({RULE_CONNECT})
#: Rules that are news, not problems: shown apart and not counted, but they
#: still fire the event and go into the history.
NOTICE_RULES = frozenset({RULE_NEW_DEVICE})
# Key part of the one new_device notice per class for private (random) MACs.
BUNDLE_RANDOM_MAC = "random_mac"
#: Rules that do not count as open problems (sensor, card, map).
NOT_COUNTED_RULES = ADVICE_RULES | NOTICE_RULES
RULES = (
    RULE_OFFLINE,
    RULE_NEW_DEVICE,
    RULE_IP_CONFLICT,
    RULE_IP_REUSED,
    RULE_UPDATE,
    RULE_BATTERY,
    RULE_SUPPLY,
    RULE_STORAGE,
    RULE_WAN,
    RULE_WARRANTY,
    RULE_END_OF_LIFE,
    RULE_CERTIFICATE,
    RULE_ROUTER_PRIVILEGES,
    RULE_VULNERABILITY,
    RULE_CONNECT,
    RULE_CONNECTION_PRIVILEGES,
    RULE_CONNECTION_FAILED,
)

SEVERITY_INFO = "info"
SEVERITY_WARNING = "warning"
SEVERITY_ERROR = "error"

STATUS_OPEN = "open"
STATUS_IGNORED = "ignored"  # ignored once
STATUS_EXCEPTION = "exception"  # covered by an exception rule
STATUS_MAINTENANCE = "maintenance"  # started during a maintenance window

SCOPE_ONCE = "once"
SCOPE_EXCEPTION = "exception"
SCOPE_VERSION = "version"  # until a newer version is offered (updates only)

# Grace periods (options; defaults in const): a device must be offline this
# long before it is a problem; the router keeps an ARP entry of a device that
# left for up to 20 minutes (FreeBSD/OPNsense default), so a shorter overlap
# is not an IP conflict.
#: Phones, laptops and cars come and go; offline is normal for them.
OFFLINE_SKIP_CLASSES = frozenset({CLASS_CLIENT, CLASS_UNKNOWN, CLASS_VEHICLE})
#: Learned outages: only these count, and the grace is this factor longer.
LEARN_MIN = timedelta(minutes=5)
#: A network-only item must exist this long before it is "new": right after
#: a restart the router can report a device before its own integration has
#: loaded, and the item is folded into that device a minute later.
NEW_DEVICE_GRACE = timedelta(minutes=5)
LEARN_MAX = timedelta(hours=24)
LEARN_FACTOR = 1.5
LEARN_SAMPLES = 5


@dataclass(slots=True)
class Problem:
    """One detected problem."""

    key: str
    rule: str
    severity: str
    ci_ids: list[str]
    since: str
    details: dict[str, Any] = field(default_factory=dict)
    status: str = STATUS_OPEN
    reason: str | None = None  # why it is ignored
    exception_id: str | None = None
    # 1-99, higher first; see prioritise(). Shown as high / medium / low.
    priority: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return asdict(self)


class ProblemManager:
    """Evaluates the rules and keeps ignore decisions."""

    def __init__(self, hass: HomeAssistant, inventory: InventoryManager) -> None:
        """Initialise the manager."""
        self.hass = hass
        self.inventory = inventory
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.problems: dict[str, Problem] = {}
        # Problem key -> {"reason", "at"}; dropped once the problem is gone.
        self._acks: dict[str, dict[str, Any]] = {}
        self.exceptions: list[dict[str, Any]] = []
        # Maintenance windows: problems starting inside one are held back.
        self.maintenance: list[dict[str, Any]] = []
        # Devices only new after this moment count as new (no flood on install).
        self._baseline: str = ""
        # When a Home Assistant device was first seen fully unavailable.
        self._unavailable_since: dict[str, datetime] = {}
        # Devices away now (since when) and the longest outage each one came
        # back from by itself, in seconds (see _learn_outages).
        self._away: dict[str, datetime] = {}
        self._learned: dict[str, list[int]] = {}
        # When an IP conflict was first seen, per problem key.
        self._conflict_since: dict[str, datetime] = {}
        self._reused_since: dict[str, datetime] = {}
        self._unsubs: list[Callable[[], None]] = []
        options = inventory.entry.options
        self.history = ProblemHistory(
            hass, int(options.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS))
        )
        self.disabled_rules = set(options.get(CONF_RULES_DISABLED) or [])
        self.offline_grace = timedelta(
            minutes=int(options.get(CONF_OFFLINE_GRACE, DEFAULT_OFFLINE_GRACE))
        )
        self.sleepy_grace = timedelta(
            minutes=int(options.get(CONF_SLEEPY_GRACE, DEFAULT_SLEEPY_GRACE))
        )
        self.battery_threshold = int(
            options.get(CONF_BATTERY_THRESHOLD, DEFAULT_BATTERY_THRESHOLD)
        )
        self.warranty_days = int(options.get(CONF_WARRANTY_DAYS, DEFAULT_WARRANTY_DAYS))
        self.cert_days = int(options.get(CONF_CERT_DAYS, DEFAULT_CERT_DAYS))
        # DHCP matchers of all integrations (MAC prefix / host name).
        self.dhcp_matchers: list[dict[str, Any]] = []
        self._names: dict[str, str] = {}  # integration domain -> name
        self._names_loading: set[str] = set()
        # All battery entities of CIs, for the overview (see _collect_batteries).
        self.batteries: list[dict[str, Any]] = []
        self.conflict_grace = timedelta(
            minutes=int(options.get(CONF_CONFLICT_GRACE, DEFAULT_CONFLICT_GRACE))
        )

    async def async_setup(self) -> None:
        """Load decisions, evaluate and start listening."""
        await self.history.async_setup()
        try:
            self.dhcp_matchers = list(await async_get_dhcp(self.hass))
        except Exception:
            _LOGGER.debug("No DHCP matchers", exc_info=True)
        stored = await self._store.async_load() or {}
        self._acks = stored.get("acks", {})
        self.exceptions = stored.get("exceptions", [])
        self.maintenance = stored.get("maintenance", [])
        self._learned = {
            k: v
            for k, v in stored.get("learned_outages", {}).items()
            if isinstance(v, list)
        }
        self._baseline = stored.get("baseline") or dt_util.utcnow().isoformat()
        if "baseline" not in stored:
            self._save()
        self._unsubs.append(
            async_dispatcher_connect(
                self.hass, SIGNAL_INVENTORY_UPDATED, self.async_evaluate
            )
        )
        if seconds := scan_interval(self.inventory.entry.options, CONF_CHECK_INTERVAL):
            self._unsubs.append(
                async_track_time_interval(
                    self.hass, self._on_interval, timedelta(seconds=seconds)
                )
            )
        self.async_evaluate()

    @callback
    def _on_interval(self, _now: datetime) -> None:
        self.async_evaluate()

    @callback
    def async_shutdown(self) -> None:
        """Stop listening."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def async_flush(self) -> None:
        """Write pending changes to disk now."""
        await self._store.async_save(self._data_to_save())
        await self.history.async_flush()

    # --- Rules -------------------------------------------------------------

    @callback
    def async_evaluate(self) -> None:
        """Run all rules and publish the result when something changed."""
        now = dt_util.utcnow()
        found: dict[str, Problem] = {}
        cis = self.inventory.cis
        options = self.inventory.entry.options
        enabled = options.get(CONF_PROBLEMS_ENABLED, True)
        batteries = self._collect_batteries(cis)
        batteries_changed = batteries != self.batteries
        self.batteries = batteries
        for problem in (
            ()
            if not enabled
            else (
                *self._check_offline(cis, now),
                *self._check_new_devices(cis),
                *self._check_ip_conflicts(cis, now),
                *self._check_reused_addresses(cis, now),
                *self._check_updates(cis),
                *self._check_batteries(),
                *self._check_supplies(cis),
                *self._check_storage(cis),
                *self._check_wan(cis),
                *self._check_lifecycle(cis),
                *self._check_certificates(cis),
                *self._check_router_privileges(),
                *self._check_vulnerabilities(cis),
                *self._check_connection_privileges(),
                *self._check_connections_failed(),
                *self._check_suggestions(cis),
            )
        ):
            if problem.rule in self.disabled_rules:
                continue
            old = self.problems.get(problem.key)
            if old is not None:
                problem.since = min(old.since, problem.since)
            found[problem.key] = problem

        dependents = count_dependents(self.inventory.relationships)
        for problem in found.values():
            services = sorted(
                {s for c in problem.ci_ids if c in cis for s in cis[c].used_by_services}
            )
            if services and problem.rule not in ADVICE_RULES:
                problem.details["services"] = services
            problem.priority = prioritise(problem, cis, dependents)

        # Ended ignores first, so a problem that came back (or got a new
        # member) opens in this same round.
        # Ignoring once lasts until the problem has gone away. Ignoring an
        # update lasts until another version is offered (an update entity
        # that is briefly unavailable, e.g. at startup, does not end it).
        gone = {
            key for key, ack in self._acks.items() if _ack_ended(ack, found.get(key))
        }
        for key in gone:
            del self._acks[key]
        if gone:
            self._save()

        self._drop_expired_exceptions(now)
        self._drop_expired_maintenance(now)
        windows = [w for w in self.maintenance if window_active(w, now)]
        for problem in found.values():
            self._apply_ignores(problem, now)
            # A problem that starts during maintenance is expected: it is
            # held back until the window ends (then it opens if still there).
            old = self.problems.get(problem.key)
            if (
                problem.status == STATUS_OPEN
                and (old is None or old.status == STATUS_MAINTENANCE)
                and any(
                    not w.get("ci_ids") or set(w["ci_ids"]) & set(problem.ci_ids)
                    for w in windows
                )
            ):
                problem.status = STATUS_MAINTENANCE
                problem.reason = next(
                    (w.get("name") for w in windows if w.get("name")), None
                )

        for key, problem in found.items():
            if (
                (
                    key not in self.problems
                    or self.problems[key].status == STATUS_MAINTENANCE
                )
                and problem.status == STATUS_OPEN
                and problem.rule not in ADVICE_RULES
                and options.get(CONF_PROBLEM_EVENTS, True)
            ):
                self.hass.bus.async_fire(
                    EVENT_PROBLEM_OPENED,
                    {
                        "key": key,
                        "rule": problem.rule,
                        "severity": problem.severity,
                        "ci_ids": problem.ci_ids,
                        "names": [cis[c].name for c in problem.ci_ids if c in cis],
                    },
                )
        if enabled:
            self.history.async_update(
                {
                    key: {
                        "rule": p.rule,
                        "severity": p.severity,
                        "ci_ids": p.ci_ids,
                        "names": [cis[c].name for c in p.ci_ids if c in cis],
                        "since": p.since,
                    }
                    for key, p in found.items()
                    if p.rule not in ADVICE_RULES and p.status != STATUS_MAINTENANCE
                },
                now,
            )
        changed = {k: p.as_dict() for k, p in found.items()} != {
            k: p.as_dict() for k, p in self.problems.items()
        }
        self.problems = found
        if changed or batteries_changed:
            async_dispatcher_send(self.hass, SIGNAL_PROBLEMS_UPDATED)

    def _check_offline(
        self, cis: dict[str, ConfigurationItem], now: datetime
    ) -> list[Problem]:
        """Devices away longer than their grace period.

        The grace period per device is the longest of: the general setting,
        the setting for sleepy devices (a battery, or a Zigbee end device),
        and what HomeCMDB learned from the device itself: an outage it came
        back from by itself, times LEARN_FACTOR (some devices are only
        reachable when active).
        """
        problems: list[Problem] = []
        unavailable = self._unavailable_devices(cis, now)
        sleepy = {
            b["ci_id"]
            for b in self.batteries
            if not b["storage"] and cis[b["ci_id"]].energy_role != ROLE_UPS
        }
        away: dict[str, datetime] = {}
        for ci in cis.values():
            if ci.disabled or ci.stale or ci.ci_class in OFFLINE_SKIP_CLASSES:
                continue
            if not ci.ha_device_id and ci.sources.get("ci_class") == SOURCE_GUESS:
                continue  # a guessed network-only device: as unknown as before
            if not (ci.present_in_ha or ci.present_in_network):
                continue
            if ci.run_state and ci.run_state != RUNNING and not ci.present_in_network:
                continue  # a VM or container that is off, often on purpose
            since: datetime | None = None
            source = None
            # Router: only devices that were online at some point.
            if ci.online is False and ci.last_seen:
                since = dt_util.parse_datetime(ci.last_seen)
                source = "router"
            elif ci.online is not True and ci.ci_id in unavailable:
                since = unavailable[ci.ci_id]
                source = "home_assistant"
            if since is None:
                continue
            away[ci.ci_id] = since
            grace = self.offline_grace
            is_sleepy = ci.ci_id in sleepy or ci.mesh_role == "end_device"
            if is_sleepy:
                grace = max(grace, self.sleepy_grace)
            if learned := self._learned_outage(ci.ci_id):
                grace = max(grace, timedelta(seconds=learned * LEARN_FACTOR))
            if now - since < grace:
                continue
            problems.append(
                Problem(
                    key=f"{RULE_OFFLINE}:{ci.ci_id}",
                    rule=RULE_OFFLINE,
                    severity=SEVERITY_WARNING,
                    ci_ids=[ci.ci_id],
                    since=since.isoformat(),
                    details={
                        "source": source,
                        "sleepy": is_sleepy,
                        "grace_minutes": int(grace.total_seconds() // 60),
                    },
                )
            )
        self._learn_outages(away, now)
        return problems

    def _learn_outages(self, away: dict[str, datetime], now: datetime) -> None:
        """Remember how long devices were away before they came back.

        A device that comes back by itself after being away (inactive,
        asleep, out of range) shows how long that normally takes. The last
        LEARN_SAMPLES outages between LEARN_MIN and LEARN_MAX are kept; it
        takes two to learn, and one long outage (a power cut) is ignored.
        """
        changed = False
        for ci_id, since in self._away.items():
            if ci_id in away:
                continue
            seconds = int((now - since).total_seconds())
            if not LEARN_MIN.total_seconds() <= seconds <= LEARN_MAX.total_seconds():
                continue
            samples = [*self._learned.get(ci_id, []), seconds][-LEARN_SAMPLES:]
            self._learned[ci_id] = samples
            changed = True
        self._away = away
        if changed:
            self._save()

    def _learned_outage(self, ci_id: str) -> int:
        """Usual outage in seconds: the second longest of the samples."""
        samples = sorted(self._learned.get(ci_id, []))
        return samples[-2] if len(samples) >= 2 else 0

    def _unavailable_devices(
        self, cis: dict[str, ConfigurationItem], now: datetime
    ) -> dict[str, datetime]:
        """CIs whose enabled HA entities are all unavailable, and since when."""
        ent_reg = er.async_get(self.hass)
        result: dict[str, datetime] = {}
        for ci in cis.values():
            if not ci.present_in_ha or not ci.ha_device_id:
                continue
            states = [
                state.state
                for device_id in ci.ha_device_ids or [ci.ha_device_id]
                for entry in er.async_entries_for_device(ent_reg, device_id)
                if (state := self.hass.states.get(entry.entity_id)) is not None
            ]
            if states and all(s == STATE_UNAVAILABLE for s in states):
                result[ci.ci_id] = self._unavailable_since.get(ci.ci_id, now)
        self._unavailable_since = result
        return result

    def _check_new_devices(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Devices on the network that Home Assistant does not know.

        Items with only a private (random) MAC are bundled into one notice
        per device class: a phone or watch that changes its address now and
        then would otherwise be "new" again each time. Such items are
        cleaned up sooner (see transient_days). Devices only seen on a WAN /
        provider interface of the router are not part of the home network.
        """
        problems: list[Problem] = []
        bundles: dict[str, list[ConfigurationItem]] = {}
        settled = (dt_util.utcnow() - NEW_DEVICE_GRACE).isoformat()
        for ci in cis.values():
            if (
                ci.ha_device_id
                or ci.first_seen > settled
                or not ci.present_in_network
                or ci.upstream  # provider equipment beyond the WAN
                or ci.stale
                or not (
                    ci.ci_class == CLASS_UNKNOWN
                    or ci.sources.get("ci_class") == SOURCE_GUESS
                )
                or ci.first_seen <= self._baseline
            ):
                continue
            if ci.random_mac:
                bundles.setdefault(ci.ci_class, []).append(ci)
                continue
            problems.append(
                Problem(
                    key=f"{RULE_NEW_DEVICE}:{ci.ci_id}",
                    rule=RULE_NEW_DEVICE,
                    severity=SEVERITY_INFO,
                    ci_ids=[ci.ci_id],
                    since=ci.first_seen,
                    details={
                        "ip_addresses": ci.ip_addresses,
                        "vendor": ci.manufacturer,
                    },
                )
            )
        days = transient_days(self.inventory.entry.options)
        for ci_class, members in sorted(bundles.items()):
            members.sort(key=lambda c: c.first_seen)
            problems.append(
                Problem(
                    key=f"{RULE_NEW_DEVICE}:{BUNDLE_RANDOM_MAC}:{ci_class}",
                    rule=RULE_NEW_DEVICE,
                    severity=SEVERITY_INFO,
                    ci_ids=[c.ci_id for c in members],
                    since=members[0].first_seen,
                    details={
                        "random_mac": True,
                        "class": ci_class,
                        "count": len(members),
                        "online": sum(1 for c in members if c.online),
                        "cleanup_days": days,
                    },
                )
            )
        return problems

    def _check_ip_conflicts(
        self, cis: dict[str, ConfigurationItem], now: datetime
    ) -> list[Problem]:
        snapshot = self.inventory.network
        if snapshot is None:
            self._conflict_since = {}
            return []
        ci_by_mac = {
            iface.address.lower(): ci.ci_id
            for ci in cis.values()
            for iface in ci.interfaces
            if iface.kind == "mac"
        }
        macs_by_ip: dict[str, list[str]] = {}
        for mac, client in snapshot.clients.items():
            for ip in live_ips(client):
                macs_by_ip.setdefault(ip, []).append(mac)
        suggested = {
            tuple(sorted((s.ci_a, s.ci_b))) for s in self.inventory.suggestions
        }
        problems: list[Problem] = []
        since_by_key: dict[str, datetime] = {}
        for ip, macs in sorted(macs_by_ip.items()):
            ci_ids = sorted({ci_by_mac[m] for m in macs if m in ci_by_mac})
            if len(macs) < 2 or len(ci_ids) == 1:
                continue  # one device with two network cards is fine
            key = f"{RULE_IP_CONFLICT}:{ip}"
            since = since_by_key[key] = self._conflict_since.get(key, now)
            if now - since < self.conflict_grace:
                continue
            clients = [snapshot.clients[m] for m in sorted(macs)]
            hints = _same_device_hints(clients, ci_ids, suggested)
            problems.append(
                Problem(
                    key=key,
                    rule=RULE_IP_CONFLICT,
                    # Two faces of one device is untidy, not an outage.
                    severity=SEVERITY_WARNING if hints else SEVERITY_ERROR,
                    ci_ids=ci_ids,
                    since=since.isoformat(),
                    details={
                        "ip": ip,
                        "macs": sorted(macs),
                        "same_device": hints,
                        "clients": [
                            {
                                "mac": c.mac,
                                "hostname": c.hostname,
                                "vendor": c.vendor,
                                "seen_in": c.seen_in,
                                "random_mac": _is_random_mac(c.mac),
                            }
                            for c in clients
                        ],
                    },
                )
            )
        self._conflict_since = since_by_key
        return problems

    def _check_reused_addresses(
        self, cis: dict[str, ConfigurationItem], now: datetime
    ) -> list[Problem]:
        """Addresses of one device that another device has now.

        They are never used to merge or relate the two; the user should know
        that the router's list is not right (any more). Waits as long as an
        IP conflict: the router forgets most old entries by itself.
        """
        snapshot = self.inventory.network
        known = snapshot.clients if snapshot is not None else {}
        problems: list[Problem] = []
        since_by_key: dict[str, datetime] = {}
        for use in (
            *self.inventory.reassigned_addresses,
            *self.inventory.address_mismatches,
        ):
            # Current device first. An item can have been folded into another.
            ci_ids = list(
                dict.fromkeys(
                    self.inventory.shown_as(ci_id)
                    for _, ci_id in (*use["current"], *use["former"])
                )
            )
            if len(ci_ids) < 2 or not set(ci_ids) <= set(cis):
                continue  # one device after all
            macs = {m for m, _ in (*use["current"], *use["former"])}
            # Other devices are another problem: an old "ignore" does not count.
            key = f"{RULE_IP_REUSED}:{use['ip']}:{','.join(sorted(macs))}"
            since = since_by_key[key] = self._reused_since.get(key, now)
            if now - since < self.conflict_grace:
                continue
            problems.append(
                Problem(
                    key=key,
                    rule=RULE_IP_REUSED,
                    severity=SEVERITY_WARNING,
                    ci_ids=ci_ids,
                    since=since.isoformat(),
                    details={
                        "ip": use["ip"],
                        "macs": sorted(macs),
                        "clients": [
                            {
                                "mac": mac,
                                "ci_id": self.inventory.shown_as(ci_id),
                                "name": item.name,
                                "has_it_now": now_there,
                                "leased": mac == use.get("leased"),
                                "online": bool(item.online),
                                # Changes every minute while online.
                                "last_seen": None if item.online else item.last_seen,
                                "reserved": mac in known and known[mac].static_lease,
                            }
                            for now_there, pairs in (
                                (True, use["current"]),
                                (False, use["former"]),
                            )
                            for mac, ci_id in pairs
                            for item in (cis[self.inventory.shown_as(ci_id)],)
                        ],
                    },
                )
            )
        self._reused_since = since_by_key
        return problems

    def _check_updates(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Update entities that offer a newer version, per CI."""
        ci_by_device: dict[str, str] = {}
        for ci in cis.values():
            if ci.disabled:
                continue
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                if device_id:
                    ci_by_device[device_id] = ci.ci_id
        ent_reg = er.async_get(self.hass)
        problems: list[Problem] = []
        for state in self.hass.states.async_all("update") if ci_by_device else ():
            if state.state != STATE_ON:
                continue
            entry = ent_reg.async_get(state.entity_id)
            if entry is None or entry.device_id not in ci_by_device:
                continue
            attrs = state.attributes
            installed = attrs.get("installed_version")
            latest = attrs.get("latest_version")
            if installed and latest and str(installed).strip() == str(latest).strip():
                continue  # "on" without a newer version: nothing to install
            summary = attrs.get("release_summary")
            problems.append(
                Problem(
                    key=f"{RULE_UPDATE}:{state.entity_id}",
                    rule=RULE_UPDATE,
                    severity=SEVERITY_WARNING,
                    ci_ids=[ci_by_device[entry.device_id]],
                    since=state.last_changed.isoformat(),
                    details={
                        "entity_id": state.entity_id,
                        "title": attrs.get("title") or attrs.get("friendly_name"),
                        "installed_version": attrs.get("installed_version"),
                        "latest_version": attrs.get("latest_version"),
                        "release_url": attrs.get("release_url"),
                        # What the update is, in the integration's words: a
                        # version such as "9.3.1-p2-d0" says little by itself.
                        "release_summary": str(summary)[:300] if summary else None,
                    },
                )
            )
        # Updates a source knows of (router firmware, host packages), for
        # CIs that have no HA update entity saying so already.
        covered = {cid for p in problems for cid in p.ci_ids}
        for ci in cis.values():
            if ci.disabled or ci.ci_id in covered:
                continue
            for update in ci.pending_updates:
                problems.append(
                    Problem(
                        key=f"{RULE_UPDATE}:{ci.ci_id}:{update.get('source')}",
                        rule=RULE_UPDATE,
                        severity=SEVERITY_WARNING,
                        ci_ids=[ci.ci_id],
                        since=dt_util.utcnow().isoformat(),
                        details={
                            "title": update.get("title"),
                            "installed_version": update.get("installed"),
                            "latest_version": update.get("latest"),
                            "count": update.get("count"),
                            "packages": update.get("packages", []),
                            "release_url": update.get("link"),
                        },
                    )
                )
        return problems

    def _collect_batteries(
        self, cis: dict[str, ConfigurationItem]
    ) -> list[dict[str, Any]]:
        """Battery entities of the CIs' Home Assistant devices.

        Generic: any integration that gives a device a battery sensor (device
        class battery, percent) or a battery binary sensor (on = low). A
        sensor "battery type" on the same device (e.g. Battery Notes) is
        shown with it. Home batteries (energy roles in STORAGE_ROLES) are
        marked "storage": low is normal for them, so they are never a problem.
        """
        ci_by_device: dict[str, str] = {}
        for ci in cis.values():
            if ci.disabled:
                continue
            for device_id in ci.ha_device_ids or [ci.ha_device_id]:
                if device_id:
                    ci_by_device[device_id] = ci.ci_id
        if not ci_by_device:
            return []
        ent_reg = er.async_get(self.hass)
        found: dict[str, dict[str, Any]] = {}
        types: dict[str, str] = {}
        for state in self.hass.states.async_all(("sensor", "binary_sensor")):
            entry = ent_reg.async_get(state.entity_id)
            if entry is None or entry.device_id not in ci_by_device:
                continue
            attrs = state.attributes
            if state.domain == "sensor" and _is_battery_type(entry, attrs):
                if state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    types[entry.device_id] = state.state
                continue
            if attrs.get("device_class") != "battery":
                continue
            ci_id = ci_by_device[entry.device_id]
            storage = cis[ci_id].energy_role in STORAGE_ROLES
            if (
                storage
                and state.domain == "sensor"
                and not is_level(
                    BatteryEntity(
                        "sensor",
                        make_key(
                            entry.translation_key, entry.original_name, entry.unique_id
                        ),
                        "battery",
                        PERCENTAGE,
                    )
                )
            ):
                continue  # a reserve or limit, not the level
            level: float | None = None
            low: bool | None = None
            if state.domain == "sensor":
                if attrs.get("unit_of_measurement") != PERCENTAGE:
                    continue  # a voltage or other reading, not a level
                try:
                    level = round(float(state.state), 1)
                except (TypeError, ValueError):
                    level = None
            elif state.state in (STATE_ON, STATE_OFF):
                low = state.state == STATE_ON
            item = found.get(ci_id)
            # One battery per CI: prefer a level over a low/ok flag.
            if item is not None and (item["level"] is not None or level is None):
                if low and item["low"] is None:
                    item["low"] = True
                continue
            found[ci_id] = {
                "ci_id": ci_id,
                "device_id": entry.device_id,
                "entity_id": state.entity_id,
                "level": level,
                "low": low if item is None else (low or item["low"]),
                "storage": storage,
                "last_changed": state.last_changed.isoformat(),
                "last_reported": getattr(
                    state, "last_reported", state.last_updated
                ).isoformat(),
            }
        for item in found.values():
            item["battery_type"] = types.get(item.pop("device_id"))
        return sorted(
            found.values(),
            key=lambda b: (b["level"] if b["level"] is not None else 101, b["ci_id"]),
        )

    def _check_batteries(self) -> list[Problem]:
        """Batteries at or below the threshold, or reported low."""
        threshold = self.battery_threshold
        problems: list[Problem] = []
        for item in self.batteries:
            if item["storage"]:
                continue
            level = item["level"]
            if level is not None:
                if level > threshold:
                    continue
                severity = (
                    SEVERITY_ERROR if level <= threshold / 4 else SEVERITY_WARNING
                )
            elif item["low"]:
                severity = SEVERITY_WARNING
            else:
                continue
            problems.append(
                Problem(
                    key=f"{RULE_BATTERY}:{item['ci_id']}",
                    rule=RULE_BATTERY,
                    severity=severity,
                    ci_ids=[item["ci_id"]],
                    since=item["last_changed"],
                    details={
                        "entity_id": item["entity_id"],
                        "level": level,
                        "threshold": threshold,
                        "battery_type": item["battery_type"],
                    },
                )
            )
        return problems

    def _check_wan(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """The router says its internet connection is down or degraded."""
        problems: list[Problem] = []
        for ci in cis.values():
            wan = ci.wan
            if not wan:
                continue
            gateway = wan.get("gateway_status")
            link = wan.get("status")
            if gateway == "offline" or (link and link != "up"):
                severity = SEVERITY_ERROR
            elif gateway in ("loss", "delay", "delay+loss"):
                severity = SEVERITY_WARNING
            else:
                continue
            problems.append(
                Problem(
                    key=f"{RULE_WAN}:{ci.ci_id}",
                    rule=RULE_WAN,
                    severity=severity,
                    ci_ids=[ci.ci_id],
                    since=dt_util.utcnow().isoformat(),
                    details={
                        "name": ", ".join(
                            str(p)
                            for p in (
                                wan.get("interface"),
                                link and f"link {link}",
                                gateway and f"gateway {gateway}",
                                wan.get("loss_pct") is not None
                                and f"{wan['loss_pct']:g}% loss",
                            )
                            if p
                        ),
                    },
                )
            )
        return problems

    def _check_storage(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Full or degraded file systems, disks whose health is not good."""
        problems: list[Problem] = []
        now = dt_util.utcnow().isoformat()
        for ci in cis.values():
            if ci.stale or not ci.storage:
                continue
            for fs in ci.storage.get("filesystems") or []:
                name = fs.get("label") or fs.get("mountpoint") or "?"
                if fs.get("health"):
                    problems.append(
                        Problem(
                            key=f"{RULE_STORAGE}:{ci.ci_id}:"
                            f"{fs.get('mountpoint') or name}:health",
                            rule=RULE_STORAGE,
                            severity=SEVERITY_ERROR,
                            ci_ids=[ci.ci_id],
                            since=now,
                            details={"name": f"{name}: {fs['health']}"},
                        )
                    )
                used = fs.get("used_percent")
                if used is None or used < STORAGE_WARN:
                    continue
                problems.append(
                    Problem(
                        key=f"{RULE_STORAGE}:{ci.ci_id}:{fs.get('mountpoint') or name}",
                        rule=RULE_STORAGE,
                        severity=SEVERITY_ERROR
                        if used >= STORAGE_ERROR
                        else SEVERITY_WARNING,
                        ci_ids=[ci.ci_id],
                        since=now,
                        details={"name": f"{name}: {used}%", "level": used},
                    )
                )
            smart = ci.storage.get("smart")
            wearout = ci.storage.get("wearout")
            if isinstance(wearout, int) and wearout <= WEAROUT_WARN:
                problems.append(
                    Problem(
                        key=f"{RULE_STORAGE}:{ci.ci_id}:wearout",
                        rule=RULE_STORAGE,
                        severity=SEVERITY_WARNING,
                        ci_ids=[ci.ci_id],
                        since=now,
                        details={"name": f"SSD wear: {wearout}% life left"},
                    )
                )
            if smart and smart not in SMART_OK:
                problems.append(
                    Problem(
                        key=f"{RULE_STORAGE}:{ci.ci_id}:smart",
                        rule=RULE_STORAGE,
                        severity=SEVERITY_WARNING
                        if smart == "BAD_ATTRIBUTE_IN_THE_PAST"
                        else SEVERITY_ERROR,
                        ci_ids=[ci.ci_id],
                        since=now,
                        details={"name": f"SMART: {smart}"},
                    )
                )
        return problems

    def _check_supplies(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Printer supplies (toner, ink, drum, ...) that are (nearly) used up."""
        problems: list[Problem] = []
        for ci in cis.values():
            low = [
                s
                for s in ci.supplies
                if s.get("level") is not None and s["level"] <= SUPPLY_THRESHOLD
            ]
            if not low or ci.stale:
                continue
            lowest = min(s["level"] for s in low)
            problems.append(
                Problem(
                    key=f"{RULE_SUPPLY}:{ci.ci_id}",
                    rule=RULE_SUPPLY,
                    severity=SEVERITY_ERROR if lowest == 0 else SEVERITY_WARNING,
                    ci_ids=[ci.ci_id],
                    since=dt_util.utcnow().isoformat(),
                    details={
                        "name": ", ".join(f"{s['name']} {s['level']}%" for s in low),
                        "level": lowest,
                        "threshold": SUPPLY_THRESHOLD,
                    },
                )
            )
        return problems

    def _check_lifecycle(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Warranty that ends soon (or just ended) and end of life."""
        today = dt_util.now().date()
        window = timedelta(days=self.warranty_days)
        problems: list[Problem] = []
        for ci in cis.values():
            if ci.stale:
                continue
            for rule, value in (
                (RULE_WARRANTY, ci.warranty_until),
                (RULE_END_OF_LIFE, ci.end_of_life),
            ):
                try:
                    day = date.fromisoformat(value) if value else None
                except ValueError:
                    day = None
                if day is None or today < day - window:
                    continue
                passed = today >= day
                if rule == RULE_WARRANTY:
                    if today > day + window:
                        continue
                    severity = SEVERITY_INFO if passed else SEVERITY_WARNING
                else:
                    severity = SEVERITY_WARNING if passed else SEVERITY_INFO
                start = datetime.combine(
                    day - window, time(), dt_util.get_default_time_zone()
                )
                problems.append(
                    Problem(
                        key=f"{rule}:{ci.ci_id}",
                        rule=rule,
                        severity=severity,
                        ci_ids=[ci.ci_id],
                        since=dt_util.as_utc(start).isoformat(),
                        details={
                            "date": day.isoformat(),
                            "days": (day - today).days,
                            "passed": passed,
                        },
                    )
                )
        return problems

    def _check_certificates(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """TLS certificates that expire soon or have expired.

        The same certificate (same fingerprint) on several CIs, such as a
        device reachable by IP and by name, is one problem.
        """
        checker = getattr(self.inventory, "certs", None)
        if checker is None:
            return []
        groups: dict[str, list[tuple[str, dict[str, Any], int]]] = {}
        for ci_id, result in sorted(checker.results.items()):
            days = checker.days_left(ci_id)
            if ci_id not in cis or days is None or days > self.cert_days:
                continue
            ident = result.get("fingerprint") or f"{result['host']}:{result['port']}"
            groups.setdefault(ident, []).append((ci_id, result, days))
        problems: list[Problem] = []
        for members in groups.values():
            ci_id, result, days = members[0]
            expired = days < 0
            expires = datetime.fromisoformat(result["expires"])
            own_ca = bool(result.get("self_signed") or result.get("private_ca"))
            severity = SEVERITY_ERROR if expired and not own_ca else SEVERITY_WARNING
            problems.append(
                Problem(
                    key=f"{RULE_CERTIFICATE}:{ci_id}",
                    rule=RULE_CERTIFICATE,
                    severity=severity,
                    ci_ids=[m[0] for m in members],
                    since=(expires - timedelta(days=self.cert_days)).isoformat(),
                    details={
                        "host": result["host"],
                        "port": result["port"],
                        "date": expires.date().isoformat(),
                        "days": days,
                        "self_signed": bool(result.get("self_signed")),
                        "private_ca": bool(result.get("private_ca")),
                        "subject": result.get("subject"),
                        "issuer": result.get("issuer"),
                    },
                )
            )
        return problems

    def _check_router_privileges(self) -> list[Problem]:
        """The router API key has more rights than HomeCMDB needs."""
        router = self.inventory.router
        ci_id = self.inventory.router_ci_id
        extra = getattr(router, "excess_privileges", None)
        if not extra or not ci_id:
            return []
        return [
            Problem(
                key=f"{RULE_ROUTER_PRIVILEGES}:{ci_id}",
                rule=RULE_ROUTER_PRIVILEGES,
                severity=SEVERITY_INFO,
                ci_ids=[ci_id],
                since=self._baseline,
                details={
                    "adapter": router.adapter.adapter_type,
                    "privileges": list(extra),
                },
            )
        ]

    def _check_connection_privileges(self) -> list[Problem]:
        """A connection's login can do more than read."""
        problems: list[Problem] = []
        for conn_id, coordinator in self.inventory.connections.items():
            data = coordinator.data
            if data is None or not data.excess_privileges:
                continue
            adapter = coordinator.adapter
            read = [
                ci
                for ci in self.inventory.cis.values()
                if ci.connection == adapter.adapter_type
            ]
            # The device itself; for Docker the first item read from it.
            ci_id = next(
                (
                    ci.ci_id
                    for ci in read
                    if ci.ci_class in ("hypervisor", "network_device")
                    or adapter.host in ci.ip_addresses
                    or (ci.hostname and ci.hostname == adapter.host)
                ),
                read[0].ci_id if read else None,
            )
            if ci_id is None:
                continue
            problems.append(
                Problem(
                    key=f"{RULE_CONNECTION_PRIVILEGES}:{conn_id}",
                    rule=RULE_CONNECTION_PRIVILEGES,
                    severity=SEVERITY_INFO,
                    ci_ids=[ci_id],
                    since=self._baseline,
                    details={
                        "adapter": coordinator.adapter.adapter_type,
                        "privileges": list(data.excess_privileges)[:10],
                    },
                )
            )
        return problems

    def _check_connections_failed(self) -> list[Problem]:
        """A connection could not be read at its last poll."""
        problems: list[Problem] = []
        for conn_id, coordinator in self.inventory.connections.items():
            if coordinator.last_update_success:
                continue
            adapter = coordinator.adapter
            ci_ids = [
                ci.ci_id
                for ci in self.inventory.cis.values()
                if ci.connection == adapter.adapter_type
                and (adapter.host in ci.ip_addresses or ci.ci_class == "hypervisor")
            ][:1]
            err = coordinator.last_exception
            cause = getattr(err, "__cause__", None) or err
            problems.append(
                Problem(
                    key=f"{RULE_CONNECTION_FAILED}:{conn_id}",
                    rule=RULE_CONNECTION_FAILED,
                    severity=SEVERITY_WARNING,
                    ci_ids=ci_ids,
                    since=self._baseline,
                    details={
                        "adapter": adapter.adapter_type,
                        "name": adapter.name,
                        "host": adapter.host,
                        "error": str(cause or "")[:300],
                    },
                )
            )
        return problems

    def _check_suggestions(self, cis: dict[str, ConfigurationItem]) -> list[Problem]:
        """Devices where logging in would give more information."""
        router = self.inventory.router
        found = find_suggestions(
            self.hass,
            cis,
            router_adapter=router.adapter.adapter_type if router else None,
            connections=list(self.inventory.entry.options.get(CONF_CONNECTIONS) or []),
            discovered=discovered_devices(self.hass),
            dhcp_matchers=self.dhcp_matchers,
        )
        unknown = {
            item["integration"]
            for item in found
            if item["integration"] and item["integration"] not in self._names
        } - self._names_loading
        if unknown:
            self._names_loading |= unknown
            self.hass.async_create_background_task(
                self._async_load_names(unknown), f"{DOMAIN} integration names"
            )
        for item in found:
            if item["target"] == TARGET_HA:
                domain = item["integration"]
                item["integration_name"] = self._names.get(domain) or domain
        return [
            Problem(
                key=f"{RULE_CONNECT}:{item['key']}",
                rule=RULE_CONNECT,
                severity=SEVERITY_INFO,
                ci_ids=item["ci_ids"],
                since=self._baseline,
                details={
                    k: item[k]
                    for k in (
                        "target",
                        "how",
                        "adapter",
                        "integration",
                        "integration_name",
                        "source",
                    )
                    if k in item
                },
            )
            for item in found
        ]

    async def _async_load_names(self, domains: set[str]) -> None:
        """Integration names for the suggestion texts, then evaluate again."""
        loaded = await async_get_integrations(self.hass, domains)
        for domain in domains:
            integration = loaded.get(domain)
            self._names[domain] = (
                integration.name
                if not isinstance(integration, BaseException)
                else domain
            )
        self.async_evaluate()

    def _check_vulnerabilities(
        self, cis: dict[str, ConfigurationItem]
    ) -> list[Problem]:
        """Known vulnerabilities (CVEs) from the optional CVE module."""
        cve = getattr(self.inventory, "cve", None)
        if cve is None:
            return []
        problems: list[Problem] = []
        for ci_id, found in cve.findings().items():
            ci = cis.get(ci_id)
            if ci is None or ci.disabled or ci.stale or not found["cves"]:
                continue
            problems.append(
                Problem(
                    key=f"{RULE_VULNERABILITY}:{ci_id}",
                    rule=RULE_VULNERABILITY,
                    severity=found["severity"],
                    ci_ids=[ci_id],
                    since=found["since"],
                    details={
                        "cpe": found["cpe"],
                        "version": found["version"],
                        "count": len(found["cves"]),
                        "cves": found["cves"][:10],
                    },
                )
            )
        return problems

    # --- Ignoring ----------------------------------------------------------

    def _apply_ignores(self, problem: Problem, now: datetime) -> None:
        for exc in self.exceptions:
            if (
                exc["rule"] == problem.rule
                and exc["ci_id"] in problem.ci_ids
                and self._exception_applies(exc, now)
            ):
                problem.status = STATUS_EXCEPTION
                problem.reason = exc.get("reason")
                problem.exception_id = exc["id"]
                return
        ack = self._acks.get(problem.key)
        if ack is not None and (
            "version" not in ack or ack["version"] == _offered_version(problem)
        ):
            problem.status = STATUS_IGNORED
            problem.reason = ack.get("reason")

    def _exception_applies(self, exc: dict[str, Any], now: datetime) -> bool:
        """An exception holds always, or only on its schedule / entity state."""
        if (exc.get("days") or exc.get("from") or exc.get("to")) and not window_active(
            {k: exc.get(k) for k in ("days", "from", "to")}, now
        ):
            return False
        if entity_id := exc.get("entity_id"):
            state = self.hass.states.get(entity_id)
            if state is None or state.state != str(exc.get("state", "on")):
                return False
        return True

    def _drop_expired_maintenance(self, now: datetime) -> None:
        keep = [
            w
            for w in self.maintenance
            if not w.get("end")
            or (end := dt_util.parse_datetime(w["end"])) is None
            or end > now
        ]
        if len(keep) != len(self.maintenance):
            self.maintenance = keep
            self._save()

    @callback
    def async_add_maintenance(self, window: dict[str, Any]) -> dict[str, Any]:
        """Add a maintenance window: once (start-end) and/or weekly (days, times)."""
        clean = validate_window(window)
        clean["id"] = ulid_util.ulid_now()
        clean["name"] = str(window.get("name") or "").strip()[:100]
        clean["ci_ids"] = [str(c) for c in window.get("ci_ids") or []]
        self.maintenance.append(clean)
        self._save()
        self.async_evaluate()
        return {"id": clean["id"]}

    @callback
    def async_delete_maintenance(self, window_id: str) -> None:
        """Remove a maintenance window."""
        keep = [w for w in self.maintenance if w["id"] != window_id]
        if len(keep) == len(self.maintenance):
            raise ValueError(f"Unknown maintenance window {window_id}")
        self.maintenance = keep
        self._save()
        self.async_evaluate()

    def _drop_expired_exceptions(self, now: datetime) -> None:
        keep = [
            exc
            for exc in self.exceptions
            if not exc.get("until")
            or (until := dt_util.parse_datetime(exc["until"])) is None
            or until > now
        ]
        if len(keep) != len(self.exceptions):
            self.exceptions = keep
            self._save()

    @callback
    def async_ignore(
        self,
        key: str,
        scope: str,
        reason: str = "",
        ci_id: str | None = None,
        until: str | None = None,
        conditions: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ignore a problem once, or add an exception for its CI and rule.

        ``conditions`` (exceptions only): ``days`` (0 = Monday), ``from`` and
        ``to`` ("HH:MM", local time) for a schedule; ``entity_id`` and
        ``state`` to hold only while that entity has that state.
        """
        problem = self.problems.get(key)
        if problem is None:
            raise ValueError(f"Unknown problem {key}")
        if scope in (SCOPE_ONCE, SCOPE_VERSION):
            ack = {"reason": reason, "at": dt_util.utcnow().isoformat()}
            if scope == SCOPE_VERSION:
                if problem.rule != RULE_UPDATE:
                    raise ValueError("Only updates can be ignored until a new version")
                ack["version"] = _offered_version(problem)
            if problem.details.get("random_mac"):
                # A bundle: confirming covers the items in it now; one
                # that joins later opens the notice again.
                ack["ci_ids"] = list(problem.ci_ids)
            self._acks[key] = ack
            result: dict[str, Any] = {}
        else:
            ci_id = ci_id or problem.ci_ids[0]
            if ci_id not in problem.ci_ids:
                raise ValueError(f"{ci_id} is not part of problem {key}")
            if until is not None:
                parsed = dt_util.parse_datetime(until) or (
                    datetime.combine(
                        d, datetime.max.time(), tzinfo=dt_util.get_default_time_zone()
                    )
                    if (d := dt_util.parse_date(until))
                    else None
                )
                if parsed is None:
                    raise ValueError(f"Invalid date {until}")
                until = dt_util.as_utc(parsed).isoformat()
            exc = {
                "id": ulid_util.ulid_now(),
                "ci_id": ci_id,
                "rule": problem.rule,
                "reason": reason,
                "created": dt_util.utcnow().isoformat(),
                "until": until,
                **validate_conditions(conditions or {}),
            }
            self.exceptions.append(exc)
            result = {"exception_id": exc["id"]}
        self._save()
        self.async_evaluate()
        return result

    @callback
    def async_unignore(self, key: str) -> None:
        """Show a problem that was ignored once again."""
        if self._acks.pop(key, None) is None:
            raise ValueError(f"Problem {key} is not ignored")
        self._save()
        self.async_evaluate()

    @callback
    def async_delete_exception(self, exception_id: str) -> None:
        """Remove an exception rule."""
        keep = [e for e in self.exceptions if e["id"] != exception_id]
        if len(keep) == len(self.exceptions):
            raise ValueError(f"Unknown exception {exception_id}")
        self.exceptions = keep
        self._save()
        self.async_evaluate()

    @property
    def open_count(self) -> int:
        """Number of problems that are not ignored."""
        return sum(
            1
            for p in self.problems.values()
            if p.status == STATUS_OPEN and p.rule not in NOT_COUNTED_RULES
        )

    def as_dict(self) -> dict[str, Any]:
        """Problems and exceptions for the panel."""
        return {
            "problems": [p.as_dict() for p in self.problems.values()],
            "exceptions": self.exceptions,
            "maintenance": self.maintenance,
            "maintenance_active": any(
                window_active(w, dt_util.utcnow()) for w in self.maintenance
            ),
            "batteries": self.batteries,
            "battery_threshold": self.battery_threshold,
            "warranty_days": self.warranty_days,
            "cert_days": self.cert_days,
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "baseline": self._baseline,
            "acks": self._acks,
            "exceptions": self.exceptions,
            "maintenance": self.maintenance,
            "learned_outages": self._learned,
        }


# --- Schedules and maintenance windows ----------------------------------------

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def validate_conditions(conditions: dict[str, Any]) -> dict[str, Any]:
    """Clean schedule (days, from, to) and entity-state conditions."""
    out: dict[str, Any] = {}
    days = conditions.get("days")
    if days:
        days = sorted({int(d) for d in days})
        if any(d < 0 or d > 6 for d in days):
            raise ValueError("Days are 0 (Monday) to 6 (Sunday)")
        out["days"] = days
    for key in ("from", "to"):
        if value := conditions.get(key):
            if not _TIME_RE.match(str(value)):
                raise ValueError(f"Invalid time {value}")
            out[key] = str(value)
    if ("from" in out) != ("to" in out):
        raise ValueError("Give both a start and an end time")
    if entity_id := str(conditions.get("entity_id") or "").strip():
        if not re.match(r"^[a-z_]+\.[a-z0-9_]+$", entity_id):
            raise ValueError(f"Invalid entity {entity_id}")
        out["entity_id"] = entity_id
        out["state"] = str(conditions.get("state") or "on").strip()
    return out


def validate_window(window: dict[str, Any]) -> dict[str, Any]:
    """A maintenance window: start/end (once) and/or days/from/to (weekly)."""
    out = validate_conditions({k: window.get(k) for k in ("days", "from", "to")})
    for key in ("start", "end"):
        if value := window.get(key):
            parsed = dt_util.parse_datetime(str(value))
            if parsed is None:
                raise ValueError(f"Invalid date and time {value}")
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
            out[key] = dt_util.as_utc(parsed).isoformat()
    if "start" in out and "end" in out and out["end"] <= out["start"]:
        raise ValueError("The end must be after the start")
    if not ({"start", "end", "days", "from"} & out.keys()):
        raise ValueError("Give a period or a weekly schedule")
    return out


def window_active(window: dict[str, Any], now: datetime) -> bool:
    """Whether a schedule / maintenance window covers this moment.

    start/end bound it once; days and from/to (local time) repeat weekly. A
    from later than to runs past midnight (22:00-06:00); its days are the
    days it starts on.
    """
    start = dt_util.parse_datetime(window.get("start") or "")
    end = dt_util.parse_datetime(window.get("end") or "")
    if (start and now < start) or (end and now >= end):
        return False
    local = dt_util.as_local(now)
    days = window.get("days")
    if window.get("from") and window.get("to"):
        begin, finish = _minutes(window["from"]), _minutes(window["to"])
        minute = local.hour * 60 + local.minute
        if begin <= finish:
            inside, day = begin <= minute < finish, local.weekday()
        elif minute >= begin:
            inside, day = True, local.weekday()
        else:
            inside, day = minute < finish, (local.weekday() - 1) % 7
        return inside and (not days or day in days)
    return not days or local.weekday() in days


# --- Priority ----------------------------------------------------------------

SEVERITY_BASE = {SEVERITY_ERROR: 70, SEVERITY_WARNING: 45, SEVERITY_INFO: 20}
#: How much a rule matters compared to others of the same severity.
RULE_WEIGHT = {
    RULE_IP_CONFLICT: 10,
    RULE_IP_REUSED: -5,
    RULE_VULNERABILITY: 5,
    RULE_OFFLINE: 5,
    RULE_CONNECTION_FAILED: 5,
    RULE_CERTIFICATE: 0,
    RULE_UPDATE: 0,
    RULE_BATTERY: 0,
    RULE_SUPPLY: 0,
    RULE_STORAGE: 5,
    RULE_WAN: 10,
    RULE_NEW_DEVICE: -5,
    RULE_ROUTER_PRIVILEGES: -5,
    RULE_CONNECTION_PRIVILEGES: -5,
    RULE_END_OF_LIFE: -5,
    RULE_WARRANTY: -10,
    RULE_CONNECT: -5,
}
#: Devices others depend on: trouble there affects more.
INFRA_CLASSES = frozenset({CLASS_NETWORK_DEVICE, CLASS_HYPERVISOR, CLASS_HARDWARE})
PRIORITY_HIGH = 65
PRIORITY_MEDIUM = 40


def count_dependents(relationships: list[Any]) -> dict[str, int]:
    """CI id -> number of CIs that hang off it (connected to, run on, ...)."""
    counts: dict[str, int] = {}
    for rel in relationships:
        counts[rel.to_ci] = counts.get(rel.to_ci, 0) + 1
    return counts


def prioritise(
    problem: Problem, cis: dict[str, ConfigurationItem], dependents: dict[str, int]
) -> int:
    """Priority 1-99: severity, then the kind of problem and its impact.

    Generic: severity sets the base; the rule weighs it (a known exploited
    vulnerability or an IP conflict outranks an expiring warranty); a device
    that others depend on (router, switch, access point, hypervisor, mesh
    router) or a Zigbee coordinator counts more, the more items hang off it,
    and more again when a business service needs it (see services.py).
    """
    score = SEVERITY_BASE.get(problem.severity, 20)
    score += RULE_WEIGHT.get(problem.rule, 0)
    details = problem.details
    if problem.rule == RULE_VULNERABILITY and any(
        c.get("kev") for c in details.get("cves", [])
    ):
        score += 15  # known to be exploited
    if problem.rule == RULE_IP_CONFLICT and details.get("same_device"):
        score -= 10  # probably one device seen twice
    if problem.rule == RULE_CONNECT and details.get("source") == "discovered":
        score += 5  # Home Assistant found it itself: one click away
    impact = 0
    for ci_id in problem.ci_ids:
        ci = cis.get(ci_id)
        if ci is None:
            continue
        extra = 10 if ci.ci_class in INFRA_CLASSES else 0
        if ci.mesh_role == "coordinator":
            extra = 10
        extra += min(15, 3 * dependents.get(ci_id, 0))
        # Something the household uses (a business service) needs it.
        extra += min(10, 5 * len(ci.used_by_services))
        impact = max(impact, extra)
    if problem.rule not in ADVICE_RULES:
        score += impact
    return max(1, min(99, score))


def priority_level(priority: int) -> str:
    """high / medium / low."""
    if priority >= PRIORITY_HIGH:
        return "high"
    if priority >= PRIORITY_MEDIUM:
        return "medium"
    return "low"


def _is_battery_type(entry: er.RegistryEntry, attrs: dict[str, Any]) -> bool:
    """A text sensor that names the battery type (e.g. "CR2032")."""
    if attrs.get("device_class") or attrs.get("unit_of_measurement"):
        return False
    key = entry.translation_key or entry.unique_id or entry.entity_id
    return "battery_type" in str(key).lower()


def _offered_version(problem: Problem) -> str:
    """The version an update problem offers ("" for other problems)."""
    return str(problem.details.get("latest_version") or "")


def _ack_ended(ack: dict[str, Any], problem: Problem | None) -> bool:
    """Whether an "ignore once" or "ignore until next version" has ended."""
    if "version" in ack:
        return problem is not None and ack["version"] != _offered_version(problem)
    if "ci_ids" in ack:
        return problem is None or not set(problem.ci_ids) <= set(ack["ci_ids"])
    return problem is None


def _is_random_mac(mac: str) -> bool:
    """A locally administered ("private", randomised) MAC address."""
    try:
        return bool(int(mac[1], 16) & 2)
    except (IndexError, ValueError):
        return False


def _same_device_hints(
    clients: list[NetworkClient],
    ci_ids: list[str],
    suggested: set[tuple[str, ...]],
) -> list[str]:
    """Why the clients sharing an IP may be one device (empty if no reason)."""
    hints: list[str] = []
    names = {c.hostname.lower() for c in clients if c.hostname}
    if len(names) == 1 and all(c.hostname for c in clients):
        hints.append("same_hostname")
    if len(ci_ids) == 2 and tuple(ci_ids) in suggested:
        hints.append("merge_suggestion")
    if any(_is_random_mac(c.mac) for c in clients):
        hints.append("random_mac")
    return hints
