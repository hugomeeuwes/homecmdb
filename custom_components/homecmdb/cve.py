"""Optional vulnerability check (CVE) per configuration item.

Off by default. When switched on, once a day:

1. Each CI with a manufacturer, model and firmware version gets a CPE
   (Common Platform Enumeration) product name: one set by hand, or found in
   the NVD CPE dictionary by "manufacturer model". Ambiguous hits are not
   used; they are offered as candidates to pick from in the panel.
2. The CVEs of that product are fetched from the NVD (API 2.0) and checked
   locally against the firmware version (exact versions and ranges).
3. CVEs are ranked with CISA KEV (known to be exploited) and FIRST EPSS
   (chance of exploitation in the next 30 days).

Only product names (manufacturer/model words, CPE names) and CVE ids leave
the house: no names, IP or MAC addresses. Everything is cached locally, so
a restart does not query again. Results show up as problems ("vulnerability").
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CLASS_SERVICE, DOMAIN

_LOGGER = logging.getLogger(__name__)

SIGNAL_CVE_UPDATED = f"{DOMAIN}_cve_updated"
STORAGE_KEY = f"{DOMAIN}.cve"
STORAGE_VERSION = 1

NVD_CPES = "https://services.nvd.nist.gov/rest/json/cpes/2.0"
NVD_CVES = "https://services.nvd.nist.gov/rest/json/cves/2.0"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_URL = "https://api.first.org/data/v1/epss"

RUN_INTERVAL = timedelta(days=1)
FIRST_RUN_DELAY = 300  # seconds after start, so startup stays quick
CPE_CACHE_DAYS = 30  # product names hardly change
CVE_CACHE = timedelta(hours=20)
# NVD allows 5 requests per 30 s without a key, 50 with one.
DELAY_NO_KEY = 6.5
DELAY_WITH_KEY = 0.7
TIMEOUT = aiohttp.ClientTimeout(total=60)
MAX_CANDIDATES = 8

_VERSION_RE = re.compile(r"v?(\d[\w.\-+]*)", re.IGNORECASE)
_CPE_ESCAPE = re.compile(r"[^a-z0-9_.\-]")


def normalize_version(firmware: str | None) -> str | None:
    """The version number in a firmware string ("V1.2.3 build 5" -> 1.2.3)."""
    if not firmware:
        return None
    match = _VERSION_RE.search(firmware.strip())
    return match.group(1).lower().rstrip(".-") if match else None


def cpe_parts(cpe: str) -> list[str]:
    """Split a CPE 2.3 name into its 13 parts (escaped colons kept)."""
    parts = re.split(r"(?<!\\):", cpe)
    return parts + ["*"] * (13 - len(parts))


def cpe_base(cpe: str) -> str | None:
    """'cpe:2.3:part:vendor:product' of a CPE name, or None if invalid."""
    parts = cpe_parts(cpe.strip().lower())
    if parts[:2] != ["cpe", "2.3"] or parts[2] not in ("h", "o", "a", "*"):
        return None
    if parts[3] in ("", "*") or parts[4] in ("", "*"):
        return None
    return ":".join(parts[:5])


def _version_key(version: str) -> tuple:
    """Compare versions part by part: numbers as numbers, text as text."""
    key: list[tuple[int, Any]] = []
    for piece in re.findall(r"\d+|[a-z]+", version.lower()):
        key.append((1, int(piece)) if piece.isdigit() else (0, piece))
    return tuple(key)


def version_matches(match: dict[str, Any], version: str) -> bool:
    """Whether an NVD cpeMatch criterion covers this version."""
    crit_version = cpe_parts(match.get("criteria", ""))[5].replace("\\", "")
    has_range = any(
        k in match
        for k in (
            "versionStartIncluding",
            "versionStartExcluding",
            "versionEndIncluding",
            "versionEndExcluding",
        )
    )
    mine = _version_key(version)
    if crit_version not in ("*", "-", "") and not has_range:
        return _version_key(crit_version) == mine
    if not has_range:
        return crit_version == "*"  # all versions
    if (v := match.get("versionStartIncluding")) and mine < _version_key(v):
        return False
    if (v := match.get("versionStartExcluding")) and mine <= _version_key(v):
        return False
    if (v := match.get("versionEndIncluding")) and mine > _version_key(v):
        return False
    end = match.get("versionEndExcluding")
    return not (end and mine >= _version_key(end))


def affected(cve: dict[str, Any], base: str, version: str) -> bool:
    """Whether a CVE record lists this product version as vulnerable."""
    _, _, _, vendor, product = base.split(":")
    for config in cve.get("configurations", []):
        for node in config.get("nodes", []):
            for match in node.get("cpeMatch", []):
                if not match.get("vulnerable"):
                    continue
                parts = cpe_parts(match.get("criteria", "").lower())
                if parts[3] != vendor or parts[4] != product:
                    continue
                if version_matches(match, version):
                    return True
    return False


def summarize(cve: dict[str, Any]) -> dict[str, Any]:
    """The few fields of a CVE record that HomeCMDB keeps."""
    score = None
    severity = None
    metrics = cve.get("metrics", {})
    for key in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        if metrics.get(key):
            data = metrics[key][0].get("cvssData", {})
            score = data.get("baseScore")
            severity = data.get("baseSeverity") or metrics[key][0].get("baseSeverity")
            break
    text = next(
        (d["value"] for d in cve.get("descriptions", []) if d.get("lang") == "en"), ""
    )
    return {
        "id": cve.get("id"),
        "cvss": score,
        "cvss_severity": (severity or "").lower() or None,
        "published": (cve.get("published") or "")[:10] or None,
        "summary": text[:300],
    }


def problem_severity(cves: list[dict[str, Any]]) -> str:
    """error: exploited or critical; warning: high; info: the rest."""
    if any(
        c.get("kev") or (c.get("cvss") or 0) >= 9 or (c.get("epss") or 0) >= 0.5
        for c in cves
    ):
        return "error"
    if any((c.get("cvss") or 0) >= 7 for c in cves):
        return "warning"
    return "info"


def _rank(cve: dict[str, Any]) -> tuple:
    return (not cve.get("kev"), -(cve.get("epss") or 0), -(cve.get("cvss") or 0))


class CveChecker:
    """Finds known vulnerabilities for the CIs once a day."""

    def __init__(
        self, hass: HomeAssistant, inventory: Any, api_key: str | None = None
    ) -> None:
        """Initialise the checker."""
        self.hass = hass
        self.inventory = inventory
        self.api_key = api_key or None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._data: dict[str, Any] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        self._last_request = 0.0
        self.last_run: str | None = None
        self.last_error: str | None = None

    # --- Lifecycle -----------------------------------------------------------

    async def async_setup(self) -> None:
        """Load the cache and plan the daily run."""
        self._data = await self._store.async_load() or {}
        for key in ("manual", "cpes", "products", "since", "epss"):
            self._data.setdefault(key, {})
        self._data.setdefault("kev", {"at": None, "ids": []})
        self.last_run = self._data.get("last_run")
        self._unsubs.append(
            async_call_later(self.hass, FIRST_RUN_DELAY, self._on_timer)
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_timer, RUN_INTERVAL)
        )

    @callback
    def async_shutdown(self) -> None:
        """Stop timers and a running check."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task and not self._task.done():
            self._task.cancel()

    async def async_flush(self) -> None:
        """Write the cache now."""
        await self._store.async_save(self._data)

    @callback
    def _on_timer(self, _now: Any) -> None:
        self.async_start()

    @property
    def running(self) -> bool:
        """Whether a check is busy."""
        return self._task is not None and not self._task.done()

    @callback
    def async_start(self) -> None:
        """Start a check in the background (no-op when one is running)."""
        if not self.running:
            self._task = self.hass.async_create_background_task(
                self.async_run(), f"{DOMAIN}_cve_check"
            )

    # --- Manual product names --------------------------------------------------

    @callback
    def async_set_cpe(self, ci_id: str, cpe: str | None) -> None:
        """Set (or clear) the CPE product of a CI by hand."""
        if cpe:
            base = cpe_base(cpe)
            if base is None:
                raise ValueError(f"Not a valid CPE 2.3 name: {cpe}")
            self._data["manual"][ci_id] = base
        else:
            self._data["manual"].pop(ci_id, None)
        self._store.async_delay_save(lambda: self._data, 5)
        async_dispatcher_send(self.hass, SIGNAL_CVE_UPDATED)

    # --- Results ---------------------------------------------------------------

    def _candidates(self) -> dict[str, tuple[str | None, str | None, str]]:
        """CI id -> (CPE base or None, version, lookup key) for checkable CIs."""
        result: dict[str, tuple[str | None, str | None, str]] = {}
        for ci in self.inventory.cis.values():
            if ci.disabled or ci.stale or ci.ci_class == CLASS_SERVICE:
                continue
            version = normalize_version(ci.firmware)
            manual = self._data["manual"].get(ci.ci_id)
            if manual:
                result[ci.ci_id] = (manual, version, "")
                continue
            if not (ci.manufacturer and ci.model and version):
                continue
            key = f"{ci.manufacturer} {ci.model}".strip().lower()
            entry = self._data["cpes"].get(key) or {}
            result[ci.ci_id] = (entry.get("cpe"), version, key)
        return result

    def findings(self) -> dict[str, dict[str, Any]]:
        """CI id -> matching CVEs (ranked), with CPE, version and severity."""
        out: dict[str, dict[str, Any]] = {}
        kev = set(self._data["kev"].get("ids", []))
        epss = self._data["epss"]
        for ci_id, (base, version, _key) in self._candidates().items():
            if not base or not version:
                continue
            product = self._data["products"].get(base)
            if not product:
                continue
            cves = [
                {
                    **c,
                    "kev": c["id"] in kev,
                    "epss": epss.get(c["id"]),
                }
                for c in product["cves"]
                if version in c.get("versions", {}).get("hit", [])
            ]
            if not cves:
                continue
            cves = [
                {k: v for k, v in c.items() if k != "versions"}
                for c in sorted(cves, key=_rank)
            ]
            out[ci_id] = {
                "cpe": f"{base}:{version}",
                "version": version,
                "cves": cves,
                "severity": problem_severity(cves),
                "since": self._data["since"].get(ci_id) or dt_util.utcnow().isoformat(),
            }
        return out

    def status(self) -> dict[str, Any]:
        """Per CI: CPE (and where it came from), candidates, CVE count."""
        found = self.findings()
        items: dict[str, Any] = {}
        for ci_id, (base, version, key) in self._candidates().items():
            entry = self._data["cpes"].get(key, {}) if key else {}
            items[ci_id] = {
                "cpe": base,
                "source": "manual" if not key else ("auto" if base else None),
                "candidates": entry.get("candidates", []),
                "version": version,
                "count": len(found.get(ci_id, {}).get("cves", [])),
                "cves": found.get(ci_id, {}).get("cves", [])[:20],
            }
        return {
            "running": self.running,
            "last_run": self.last_run,
            "last_error": self.last_error,
            "items": items,
        }

    # --- The check -------------------------------------------------------------

    async def async_run(self) -> None:
        """Look up products and CVEs, then KEV and EPSS; publish the result."""
        session = async_get_clientsession(self.hass)
        now = dt_util.utcnow()
        self.last_error = None
        async_dispatcher_send(self.hass, SIGNAL_CVE_UPDATED)
        try:
            await self._lookup_products(session, now)
            await self._fetch_cves(session, now)
            await self._fetch_kev(session, now)
            await self._fetch_epss(session)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - keep what we have
            self.last_error = str(err) or type(err).__name__
            _LOGGER.warning("Vulnerability check incomplete: %s", self.last_error)
        current = self.findings()
        for ci_id in current:
            self._data["since"].setdefault(ci_id, now.isoformat())
        for ci_id in set(self._data["since"]) - set(current):
            del self._data["since"][ci_id]
        self.last_run = self._data["last_run"] = now.isoformat()
        await self._store.async_save(self._data)
        async_dispatcher_send(self.hass, SIGNAL_CVE_UPDATED)

    async def _get(
        self, session: aiohttp.ClientSession, url: str, params: dict[str, Any]
    ) -> Any:
        """GET JSON; NVD calls are spaced to stay within its rate limit."""
        headers = {}
        if url.startswith("https://services.nvd.nist.gov"):
            delay = DELAY_WITH_KEY if self.api_key else DELAY_NO_KEY
            wait = self._last_request + delay - self.hass.loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request = self.hass.loop.time()
            if self.api_key:
                headers["apiKey"] = self.api_key
        async with session.get(
            url, params=params, headers=headers, timeout=TIMEOUT
        ) as resp:
            if resp.status == 404:
                return {}
            resp.raise_for_status()
            return await resp.json(content_type=None)

    async def _lookup_products(
        self, session: aiohttp.ClientSession, now: datetime
    ) -> None:
        """Find the CPE product for each manufacturer + model (cached)."""
        keys = {key for _b, _v, key in self._candidates().values() if key}
        for key in sorted(keys):
            entry = self._data["cpes"].get(key)
            if entry and now - dt_util.parse_datetime(entry["at"]) < timedelta(
                days=CPE_CACHE_DAYS
            ):
                continue
            data = await self._get(
                session, NVD_CPES, {"keywordSearch": key, "resultsPerPage": 100}
            )
            bases: dict[str, str] = {}
            for product in data.get("products", []):
                cpe = product.get("cpe", {})
                if cpe.get("deprecated"):
                    continue
                base = cpe_base(cpe.get("cpeName", ""))
                if base:
                    title = next(
                        (
                            t["title"]
                            for t in cpe.get("titles", [])
                            if t.get("lang") == "en"
                        ),
                        base,
                    )
                    bases.setdefault(base, title)
            # Firmware ("o") and hardware ("h") of one product count as one.
            products = {b.split(":", 3)[3] for b in bases}
            chosen = None
            if len(products) == 1:
                chosen = next(
                    (b for b in bases if b.split(":")[2] == "o"), next(iter(bases))
                )
            self._data["cpes"][key] = {
                "cpe": chosen,
                "candidates": [
                    {"cpe": b, "title": t}
                    for b, t in list(bases.items())[:MAX_CANDIDATES]
                ]
                if chosen is None
                else [],
                "at": now.isoformat(),
            }
            self._store.async_delay_save(lambda: self._data, 30)

    async def _fetch_cves(self, session: aiohttp.ClientSession, now: datetime) -> None:
        """CVEs per product (cached); matched against the versions in use."""
        versions: dict[str, set[str]] = {}
        for base, version, _key in self._candidates().values():
            if base and version:
                versions.setdefault(base, set()).add(version)
        for base, wanted in versions.items():
            product = self._data["products"].get(base)
            fresh = product and now - dt_util.parse_datetime(product["at"]) < CVE_CACHE
            if not fresh:
                records: list[dict[str, Any]] = []
                start = 0
                while True:
                    data = await self._get(
                        session,
                        NVD_CVES,
                        {
                            "virtualMatchString": base,
                            "noRejected": "",
                            "startIndex": start,
                            "resultsPerPage": 2000,
                        },
                    )
                    batch = [v["cve"] for v in data.get("vulnerabilities", [])]
                    records += batch
                    start += len(batch)
                    if not batch or start >= data.get("totalResults", 0):
                        break
                product = {
                    "at": now.isoformat(),
                    "records": [
                        {
                            "cve": summarize(r),
                            "configurations": r.get("configurations", []),
                        }
                        for r in records
                    ],
                }
            else:
                product = {
                    "at": product["at"],
                    "records": product.get("records", []),
                }
            cves = []
            for record in product["records"]:
                hit = [v for v in wanted if affected(record, base, v)]
                if hit:
                    cves.append({**record["cve"], "versions": {"hit": hit}})
            self._data["products"][base] = {**product, "cves": cves}

    async def _fetch_kev(self, session: aiohttp.ClientSession, now: datetime) -> None:
        kev = self._data["kev"]
        if kev.get("at") and now - dt_util.parse_datetime(kev["at"]) < CVE_CACHE:
            return
        data = await self._get(session, KEV_URL, {})
        self._data["kev"] = {
            "at": now.isoformat(),
            "ids": sorted(
                v["cveID"] for v in data.get("vulnerabilities", []) if "cveID" in v
            ),
        }

    async def _fetch_epss(self, session: aiohttp.ClientSession) -> None:
        ids = sorted(
            {
                c["id"]
                for p in self._data["products"].values()
                for c in p.get("cves", [])
            }
        )
        scores: dict[str, float] = {}
        for i in range(0, len(ids), 50):
            data = await self._get(
                session, EPSS_URL, {"cve": ",".join(ids[i : i + 50])}
            )
            for row in data.get("data", []):
                try:
                    scores[row["cve"]] = float(row["epss"])
                except (KeyError, TypeError, ValueError):
                    continue
        self._data["epss"] = scores
