"""Port scan: which doors does a little-known device leave open?

For an item that little is known about, the open TCP ports often tell what
kind of device it is: a printer listens on 9100, a Chromecast on 8009, an
iPhone on 62078. The result is only ever a suggestion, with the ports as its
reason; the class changes when the user accepts it.

Two ways to run it:

* the *Port scan* button of an item, always available for little-known items;
* the module (off by default): little-known items that are online are scanned
  by themselves, one at a time, each at most once a week.

Only private IPv4 addresses of items in the inventory are contacted, never
the internet and never equipment on the provider's side of the router. A
connection is opened and closed again: nothing is sent and nobody logs in.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import ipaddress
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_HYPERVISOR,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_NETWORK_DEVICE,
    CLASS_UNKNOWN,
    DOMAIN,
    SOURCE_MANUAL,
)
from .models import ConfigurationItem
from .names import CLEAR, rate

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.port_scan"
STORAGE_VERSION = 1

# Seconds per port: a lost first packet is sent again after one second.
TIMEOUT = 2.5
FIRST_PORT = 80
FIRST_TIMEOUT = 5.0
# A look-up on the network fails after about three seconds. A quicker "host
# unreachable" is a firewall that says no.
ABSENT_AFTER = 1.0
MAX_ADDRESSES = 2  # of one device
PARALLEL = 12  # ports at a time: gentle for the device and the Raspberry Pi
START_DELAY = 300  # seconds after start, when the router has been read
CHECK_INTERVAL = timedelta(hours=1)  # looks for items that are due
RESCAN = timedelta(days=7)
RETRY = timedelta(days=1)  # no answer at all: probably asleep
PAUSE = 2.0  # seconds between two devices
MAX_PER_RUN = 20

# The ports that are tried, with what usually listens there.
PORTS: dict[int, str] = {
    21: "FTP",
    22: "SSH",
    23: "Telnet",
    53: "DNS",
    80: "HTTP",
    111: "RPC",
    135: "Windows RPC",
    139: "NetBIOS",
    443: "HTTPS",
    445: "SMB",
    515: "LPD",
    548: "AFP",
    554: "RTSP",
    631: "IPP",
    873: "rsync",
    1255: "HEOS",
    1400: "Sonos",
    1443: "Sonos (TLS)",
    1883: "MQTT",
    2049: "NFS",
    3000: "webOS",
    3001: "webOS (TLS)",
    3389: "RDP",
    5000: "HTTP (5000)",
    5001: "HTTPS (5001)",
    5900: "VNC",
    6053: "ESPHome",
    6466: "Android TV remote",
    6467: "Android TV pairing",
    6668: "Tuya",
    7000: "AirPlay",
    8001: "Samsung TV",
    8002: "Samsung TV (TLS)",
    8006: "Proxmox VE",
    8008: "Google Cast (HTTP)",
    8009: "Google Cast",
    8060: "Roku",
    8080: "HTTP (8080)",
    8123: "Home Assistant",
    8291: "MikroTik WinBox",
    8443: "HTTPS (8443)",
    8554: "RTSP (8554)",
    8883: "MQTT (TLS)",
    9100: "JetDirect",
    32400: "Plex",
    37777: "Dahua",
    62078: "Apple device sync",
}

ANSWERED = "answered"  # open or refused: the device is there
SILENT = "silent"  # no answer to anything
ABSENT = "absent"  # nobody has this address now

LIKELY = "likely"
POSSIBLE = "possible"


class HostAbsent(Exception):
    """Nothing on the network has this address."""


@dataclass(frozen=True, slots=True)
class Rule:
    """Open ports that point to one kind of device."""

    kind: str  # text key in the panel: "ps_kind_<kind>"
    ci_class: str
    certainty: str
    every: tuple[int, ...]  # all of these are open
    some: tuple[int, ...] = ()  # and at least one of these, if any are given


# The first match wins: the most telling ports come first. A port that many
# kinds of devices use (a web page, SSH) says little and is "possible" at most.
RULES: tuple[Rule, ...] = (
    Rule("apple_mobile", CLASS_CLIENT, LIKELY, (62078,)),
    Rule("proxmox", CLASS_HYPERVISOR, LIKELY, (8006,)),
    Rule("mikrotik", CLASS_NETWORK_DEVICE, LIKELY, (8291,)),
    Rule("android_tv", CLASS_MEDIA_DEVICE, LIKELY, (6466, 6467)),
    Rule("samsung_tv", CLASS_MEDIA_DEVICE, LIKELY, (8001, 8002)),
    Rule("lg_tv", CLASS_MEDIA_DEVICE, LIKELY, (3000, 3001)),
    Rule("cast", CLASS_MEDIA_DEVICE, LIKELY, (8008, 8009)),
    Rule("sonos", CLASS_MEDIA_DEVICE, LIKELY, (1400,)),
    Rule("heos", CLASS_MEDIA_DEVICE, LIKELY, (1255,)),
    Rule("printer", CLASS_HARDWARE, LIKELY, (9100,), (515, 631)),
    Rule("camera", CLASS_IOT_DEVICE, LIKELY, (37777,)),
    Rule("camera", CLASS_IOT_DEVICE, LIKELY, (554,), (80, 443, 8080, 8554)),
    Rule("esphome", CLASS_IOT_DEVICE, LIKELY, (6053,)),
    Rule("tuya", CLASS_IOT_DEVICE, LIKELY, (6668,)),
    Rule("home_assistant", CLASS_HARDWARE, LIKELY, (8123,)),
    Rule("windows", CLASS_CLIENT, LIKELY, (135,), (139, 445, 3389)),
    Rule("nas", CLASS_HARDWARE, LIKELY, (445,), (548, 873, 2049)),
    Rule("nas", CLASS_HARDWARE, POSSIBLE, (445, 5000, 5001)),
    Rule("plex", CLASS_HARDWARE, POSSIBLE, (32400,)),
    Rule("roku", CLASS_MEDIA_DEVICE, POSSIBLE, (8060,)),
    Rule("samsung_tv", CLASS_MEDIA_DEVICE, POSSIBLE, (8002,)),
    Rule("camera", CLASS_IOT_DEVICE, POSSIBLE, (), (554, 8554)),
    Rule("mac", CLASS_CLIENT, POSSIBLE, (5900,), (445, 548, 7000)),
    Rule("airplay", CLASS_MEDIA_DEVICE, POSSIBLE, (7000,)),
    Rule("windows", CLASS_CLIENT, POSSIBLE, (3389,)),
    Rule("router_dns", CLASS_NETWORK_DEVICE, POSSIBLE, (53,)),
    Rule("mqtt", CLASS_HARDWARE, POSSIBLE, (), (1883, 8883)),
    Rule("file_server", CLASS_HARDWARE, POSSIBLE, (), (445, 548, 2049)),
    Rule("printer", CLASS_HARDWARE, POSSIBLE, (), (9100, 515)),
    Rule("linux", CLASS_HARDWARE, POSSIBLE, (22,)),
)

_PRIVATE = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def recognise(open_ports: Iterable[int]) -> dict[str, Any] | None:
    """What the open ports point to: kind, class, certainty and which ports."""
    found = set(open_ports)
    for rule in RULES:
        some = [p for p in rule.some if p in found]
        if found.issuperset(rule.every) and (some or not rule.some):
            return {
                "kind": rule.kind,
                "ci_class": rule.ci_class,
                "certainty": rule.certainty,
                "ports": sorted({*rule.every, *some}),
            }
    return None


def _private_ipv4(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    return ip.version == 4 and any(ip in net for net in _PRIVATE)


def little_known(ci: ConfigurationItem) -> bool:
    """Nobody and nothing told what this is: at most a weak guess."""
    if (
        ci.manual
        or ci.connection
        or ci.upstream
        or ci.disabled
        or ci.sources.get("ci_class") == SOURCE_MANUAL
    ):
        return False
    if ci.ci_class == CLASS_UNKNOWN:
        return True
    if ci.ha_device_id:
        return False
    return (
        ci.class_reason in ("vendor", "random_mac")
        # A name the user chose is as good as knowing it.
        or ci.sources.get("name") != SOURCE_MANUAL
        # "Maker (code)" was made from a code: what the source said counts.
        and rate(ci, ci.original_name or ci.name) != CLEAR
    )


async def _try_port(ip: str, port: int, timeout: float) -> bool | None:
    """True: open. False: refused, so the device is there. None: silence.

    Raises HostAbsent when the network itself says that nobody is there.
    """
    started = time.monotonic()
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout
        )
    except (ConnectionRefusedError, ConnectionResetError):
        return False
    except (OSError, TimeoutError) as err:
        if (
            getattr(err, "errno", None) in (errno.EHOSTUNREACH, errno.EHOSTDOWN)
            and time.monotonic() - started >= ABSENT_AFTER
        ):
            raise HostAbsent from err
        return None
    writer.close()
    with contextlib.suppress(OSError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), timeout)
    return True


async def scan_address(ip: str, timeout: float = TIMEOUT) -> tuple[list[int], str]:
    """(open ports, ANSWERED / SILENT / ABSENT) of one address."""
    # One port first, with time to look the device up on the network (ARP) and
    # to wake it. An address that nobody has is then not scanned at all.
    try:
        first = await _try_port(ip, FIRST_PORT, FIRST_TIMEOUT)
    except HostAbsent:
        return [], ABSENT
    limit = asyncio.Semaphore(PARALLEL)

    async def one(port: int) -> bool | None:
        async with limit:
            try:
                return await _try_port(ip, port, timeout)
            except HostAbsent:
                return None

    rest = [p for p in PORTS if p != FIRST_PORT]
    answers = dict(
        zip(rest, await asyncio.gather(*(one(p) for p in rest)), strict=True)
    )
    answers[FIRST_PORT] = first
    open_ports = sorted(p for p, answer in answers.items() if answer)
    heard = any(answer is not None for answer in answers.values())
    return open_ports, ANSWERED if heard else SILENT


def _state(result: dict[str, Any]) -> str:
    """How a stored scan ended (0.79.0 only kept whether anything answered)."""
    return result.get("state") or (ANSWERED if result.get("reachable") else SILENT)


class PortScanner:
    """Scans items on request and, when ``automatic``, by itself."""

    def __init__(self, hass: HomeAssistant, inventory: Any, *, automatic: bool) -> None:
        """Initialise."""
        self.hass = hass
        self.inventory = inventory
        self.automatic = automatic
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # CI id -> {"at", "address", "open", "state", "online", "dismissed"}
        self.results: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()  # one device at a time
        self._unsubs: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        # Replaceable in tests.
        self.scan = scan_address
        self.pause = PAUSE

    async def async_setup(self) -> None:
        """Load earlier results; schedule scans only when switched on."""
        self.results = (await self._store.async_load() or {}).get("results", {})
        if self.automatic:
            self._unsubs = [
                async_call_later(self.hass, START_DELAY, self._on_timer),
                async_track_time_interval(self.hass, self._on_timer, CHECK_INTERVAL),
            ]

    @callback
    def _on_timer(self, _now: datetime) -> None:
        if self._task is None or self._task.done():
            self._task = self.hass.async_create_background_task(
                self.async_scan_due(), f"{DOMAIN} port scan"
            )

    async def async_shutdown(self) -> None:
        """Stop timers and a running scan, and write what is not saved yet."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task is not None and not self._task.done():
            self._task.cancel()
        if self.results:
            await self._store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {"results": self.results}

    def _save(self) -> None:
        # Results of items that were forgotten go too.
        cis = self.inventory.cis
        self.results = {k: v for k, v in self.results.items() if k in cis}
        self._store.async_delay_save(self._data, 5)

    def _holders(self) -> tuple[dict[str, str], dict[str, set[str]]]:
        """(MAC -> its address on the wifi, address -> MACs that use it now).

        A router can list several addresses of one device, and one address for
        two devices, for a while after a change. The access point knows the one
        address that a device has now.
        """
        wifi = getattr(self.inventory, "wifi", None)
        network = getattr(self.inventory, "network", None)
        current = {
            mac.lower(): c.ip
            for mac, c in (wifi.clients if wifi else {}).items()
            if c.online and c.ip
        }
        users: dict[str, set[str]] = {}
        for mac, ip in current.items():
            users.setdefault(ip, set()).add(mac)
        claimed = set(users)
        for mac, client in (network.clients if network else {}).items():
            live = client.active_ips
            if live is None:
                live = client.ips if client.online else []
            for ip in live:
                if ip not in claimed:
                    users.setdefault(ip, set()).add(mac.lower())
        return current, users

    def addresses(
        self,
        ci: ConfigurationItem,
        holders: tuple[dict[str, str], dict[str, set[str]]] | None = None,
    ) -> list[str]:
        """Private IPv4 addresses to scan, the one in use now first.

        Never an address that another device uses now.
        """
        if ci.upstream:
            return []
        current, users = holders or self._holders()
        macs = {i.address.lower() for i in ci.interfaces if i.kind == "mac"}
        own = [
            ip
            for ip in dict.fromkeys([*(current.get(m) for m in macs), *ci.ip_addresses])
            if ip and _private_ipv4(ip) and not users.get(ip, set()) - macs
        ]
        in_use = [ip for ip in own if ip in users]
        # Without live data any known address is worth a try.
        return (in_use or own)[:MAX_ADDRESSES]

    async def async_scan(self, ci_id: str) -> dict[str, Any]:
        """Scan one item now; returns its result."""
        ci = self.inventory.cis.get(ci_id)
        if ci is None:
            raise ValueError(f"Unknown CI {ci_id}")
        addresses = self.addresses(ci)
        if not addresses:
            raise ValueError("No address on the home network to scan")
        online = ci.online
        best: tuple[str, list[int], str] | None = None
        async with self._lock:
            for address in addresses:
                open_ports, state = await self.scan(address)
                if best is None or best[2] == ABSENT or state == ANSWERED:
                    best = (address, open_ports, state)
                if state == ANSWERED:
                    break
        assert best is not None
        address, open_ports, state = best
        old = self.results.get(ci_id, {})
        self.results[ci_id] = {
            "at": dt_util.utcnow().isoformat(),
            "address": address,
            "open": open_ports,
            "state": state,
            "online": online,
            "dismissed": old.get("dismissed", []),
        }
        _LOGGER.debug("Port scan of %s: %s %s", address, state, open_ports)
        self._save()
        self.inventory.async_connection_updated()
        return self.describe(ci)

    def dismiss(self, ci_id: str) -> None:
        """Do not suggest this kind of device for this item again."""
        result = self.results.get(ci_id)
        guess = recognise(result["open"]) if result else None
        if result is None or guess is None:
            raise ValueError(f"No suggestion for {ci_id}")
        result["dismissed"] = sorted({*result.get("dismissed", []), guess["kind"]})
        self._save()

    def _is_due(self, ci: ConfigurationItem, now: datetime) -> bool:
        if not (ci.online and little_known(ci) and self.addresses(ci)):
            return False
        result = self.results.get(ci.ci_id)
        if result is None:
            return True
        wait = RESCAN if _state(result) == ANSWERED else RETRY
        return now - datetime.fromisoformat(result["at"]) >= wait

    async def async_scan_due(self) -> None:
        """Scan the little-known items whose turn it is, one by one."""
        now = dt_util.utcnow()
        due = [c.ci_id for c in self.inventory.cis.values() if self._is_due(c, now)]
        # Never scanned first, then the longest ago.
        due.sort(key=lambda i: self.results.get(i, {}).get("at", ""))
        for ci_id in due[:MAX_PER_RUN]:
            try:
                await self.async_scan(ci_id)
            except ValueError:
                continue  # gone or moved to another address in the meantime
            await asyncio.sleep(self.pause)

    def describe(self, ci: ConfigurationItem) -> dict[str, Any]:
        """The result of an item for the panel; empty when never scanned."""
        result = self.results.get(ci.ci_id)
        if result is None:
            return {}
        guess = recognise(result["open"])
        return {
            "at": result["at"],
            "address": result["address"],
            "state": _state(result),
            "online": result.get("online"),
            "open": [{"port": p, "service": PORTS.get(p, "")} for p in result["open"]],
            "guess": guess,
            # A class to accept: only when it would tell something new.
            "suggest": bool(
                guess
                and guess["ci_class"] != ci.ci_class
                and guess["kind"] not in result.get("dismissed", [])
                and little_known(ci)
            ),
        }

    @callback
    def async_apply(self, cis: dict[str, ConfigurationItem]) -> None:
        """Put the results on the items (each rebuild)."""
        holders = self._holders()
        for ci in cis.values():
            ci.port_scan = self.describe(ci)
            ci.port_scannable = little_known(ci) and bool(self.addresses(ci, holders))
