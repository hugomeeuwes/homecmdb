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
import ipaddress
import logging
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

TIMEOUT = 1.5  # seconds per port
PARALLEL = 8  # ports at a time: gentle for the device and the Raspberry Pi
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

LIKELY = "likely"
POSSIBLE = "possible"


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
    """True: open. False: refused, so the device is there. None: silence."""
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout
        )
    except (ConnectionRefusedError, ConnectionResetError):
        return False
    except (OSError, TimeoutError):
        return None
    writer.close()
    with contextlib.suppress(OSError, TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), timeout)
    return True


async def scan_address(ip: str, timeout: float = TIMEOUT) -> tuple[list[int], bool]:
    """(open ports, whether anything answered) of one address."""
    limit = asyncio.Semaphore(PARALLEL)

    async def one(port: int) -> bool | None:
        async with limit:
            return await _try_port(ip, port, timeout)

    answers = await asyncio.gather(*(one(port) for port in PORTS))
    open_ports = [p for p, a in zip(PORTS, answers, strict=True) if a]
    return open_ports, any(a is not None for a in answers)


class PortScanner:
    """Scans items on request and, when ``automatic``, by itself."""

    def __init__(self, hass: HomeAssistant, inventory: Any, *, automatic: bool) -> None:
        """Initialise."""
        self.hass = hass
        self.inventory = inventory
        self.automatic = automatic
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # CI id -> {"at", "address", "open", "reachable", "dismissed"}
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

    def address(self, ci: ConfigurationItem) -> str | None:
        """The address to scan: private IPv4, and not another device's by now."""
        if ci.upstream:
            return None
        taken: set[str] = set()
        if not ci.online:
            # Its old address may have gone to a device that is online.
            taken = {
                ip
                for other in self.inventory.cis.values()
                if other.online and other.ci_id != ci.ci_id
                for ip in other.ip_addresses
            }
        return next(
            (ip for ip in ci.ip_addresses if _private_ipv4(ip) and ip not in taken),
            None,
        )

    async def async_scan(self, ci_id: str) -> dict[str, Any]:
        """Scan one item now; returns its result."""
        ci = self.inventory.cis.get(ci_id)
        if ci is None:
            raise ValueError(f"Unknown CI {ci_id}")
        if (address := self.address(ci)) is None:
            raise ValueError("No address on the home network to scan")
        async with self._lock:
            open_ports, reachable = await self.scan(address)
        old = self.results.get(ci_id, {})
        self.results[ci_id] = {
            "at": dt_util.utcnow().isoformat(),
            "address": address,
            "open": open_ports,
            "reachable": reachable,
            "dismissed": old.get("dismissed", []),
        }
        _LOGGER.debug("Port scan of %s: %s", address, open_ports)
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
        if not (ci.online and little_known(ci) and self.address(ci)):
            return False
        result = self.results.get(ci.ci_id)
        if result is None:
            return True
        wait = RESCAN if result["reachable"] else RETRY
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
            "reachable": result["reachable"],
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
        for ci in cis.values():
            ci.port_scan = self.describe(ci)
            ci.port_scannable = little_known(ci) and self.address(ci) is not None
