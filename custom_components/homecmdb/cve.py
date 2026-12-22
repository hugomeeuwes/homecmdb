"""Optional vulnerability check (CVE) per configuration item.

Off by default. When switched on, once a day:

1. Each CI with a model gets a CPE (Common Platform Enumeration) product
   name: one set by hand, or found in the NVD CPE dictionary. The search
   uses the model (and the manufacturer, without legal suffixes such as
   "B.V." or "Inc."), and every hit is scored on how well its vendor and
   product name fit. A clear winner is used; otherwise the best hits are
   offered as candidates to pick from in the panel.
2. The CVEs of that product are fetched from the NVD (API 2.0) and checked
   locally against the firmware version (exact versions and ranges).
   Without a known version, only CVEs that the NVD lists for all versions
   of the product are reported.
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

from .const import (
    CLASS_BUSINESS_SERVICE,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_SERVICE,
    CLASS_VIRTUAL_MACHINE,
    DOMAIN,
)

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
NOT_FOUND_CACHE_DAYS = 7  # retry sooner when nothing was found
MAX_CANDIDATES = 5
MAX_TRIMS = 2  # how often a model is shortened when nothing fits
LOOKUP_VERSION = 3  # bump to redo cached product lookups after a change
ALL_VERSIONS = "*"  # stands for "version unknown": all-version CVEs only

# Error codes in last_error that the panel translates.
ERROR_API_KEY = "nvd_api_key"
ERROR_RATE_LIMIT = "nvd_rate_limit"

# Words in a manufacturer name that are no part of the brand.
_LEGAL_WORDS = {
    "ab",
    "ag",
    "as",
    "b",
    "bv",
    "co",
    "company",
    "corp",
    "corporation",
    "de",
    "electronics",
    "gmbh",
    "group",
    "holding",
    "holdings",
    "inc",
    "incorporated",
    "international",
    "kg",
    "limited",
    "llc",
    "ltd",
    "nv",
    "oy",
    "plc",
    "s",
    "sa",
    "sas",
    "spa",
    "srl",
    "systems",
    "technologies",
    "technology",
    "the",
    "v",
    "netherlands",
    "china",
    "usa",
    "europe",
}
# Brands that the NVD files under another (older or parent) vendor name.
VENDOR_ALIASES = {"signify": "philips"}

_VERSION_RE = re.compile(r"v?(\d[\w.\-+]*)", re.IGNORECASE)
_CPE_ESCAPE = re.compile(r"[^a-z0-9_.\-]")


#: Stored as the manual CPE of a CI the user marked "not applicable".
NOT_APPLICABLE = "-"


def normalize_version(firmware: str | None) -> str | None:
    """The version number in a firmware string ("V1.2.3 build 5" -> 1.2.3)."""
    if not firmware:
        return None
    match = _VERSION_RE.search(firmware.strip())
    return match.group(1).lower().rstrip(".-") if match else None


class NvdError(Exception):
    """The NVD refused a request (code in str())."""


#: Models that name a kind of thing, not a product (e.g. integrations that
#: set model "VM" or "Node"); searching the NVD for them finds nonsense.
GENERIC_MODELS = frozenset(
    {
        "vm",
        "qemu",
        "kvm",
        "lxc",
        "container",
        "node",
        "storage",
        "virtual machine",
        "service",
        "device",
        "unknown",
    }
)


def is_generic_model(model: str | None) -> bool:
    """Whether a model is a generic kind or too short to name a product
    ("VM", "Node", "1", "v2")."""
    joined = " ".join(words(model))
    compact = joined.replace(" ", "")
    if not compact:
        return False  # no model at all is another case
    return (
        joined in GENERIC_MODELS
        or len(compact) < 3
        or compact.isdigit()
        or bool(re.fullmatch(r"v\d+", compact))
    )


def words(text: str | None) -> list[str]:
    """Lower-case words of a name ("Deco M5" -> ["deco", "m5"])."""
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def vendor_name(manufacturer: str | None) -> str | None:
    """The brand of a manufacturer ("Signify Netherlands B.V." -> philips).

    Keeps a hyphenated brand together ("TP-Link" -> "tp-link")."""
    kept = [
        w
        for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (manufacturer or "").lower())
        if w not in _LEGAL_WORDS
    ]
    if not kept:
        return None
    return VENDOR_ALIASES.get(kept[0], kept[0])


def search_terms(manufacturer: str | None, model: str | None) -> list[str]:
    """NVD keyword searches to try, most specific first."""
    model_words = words(model)
    if not model_words:
        return []
    terms: list[str] = []
    vendor = vendor_name(manufacturer)
    if vendor and not set(words(vendor)) <= set(model_words):
        terms.append(" ".join([vendor, *model_words]))
    terms.append(" ".join(model_words))
    return terms


def search_plan(
    manufacturer: str | None, model: str | None
) -> list[tuple[str, str, bool]]:
    """(search words, model to score with, shortened?) to try in order.

    After the full model, the model is shortened from the end (at most
    MAX_TRIMS times), because some integrations put a user label in it
    ("SmartTag 2b skis"). A hit on a shortened model is only offered as a
    candidate, never chosen by itself."""
    plan = [(t, model or "", False) for t in search_terms(manufacturer, model)]
    model_words = words(model)
    vendor = vendor_name(manufacturer)
    for cut in range(1, MAX_TRIMS + 1):
        short = model_words[:-cut]
        if not short or is_generic_model(" ".join(short)):
            break
        lead = [vendor] if vendor and not set(words(vendor)) <= set(short) else []
        plan.append((" ".join([*lead, *short]), " ".join(short), True))
    return plan


def _compact(parts: list[str]) -> str:
    return "".join(parts)


def _family(base: str) -> tuple[str, str]:
    """Firmware, hardware and application of one product share a family."""
    _, _, _, vendor, product = base.split(":")
    for suffix in ("_firmware", "-firmware"):
        product = product.removesuffix(suffix)
    return vendor, product


def _run_in(needle: list[str], hay: list[str]) -> bool:
    """Whether the words of needle appear in hay, in a row."""
    n = len(needle)
    return n > 0 and any(hay[i : i + n] == needle for i in range(len(hay) - n + 1))


def vendor_fits(vendor: str, manufacturer: str | None) -> bool:
    """Whether a CPE vendor is the manufacturer (brand, alias or any of its
    words, e.g. "tp-link", "philips" for Signify, "apple" for Apple Inc.)."""
    theirs = _compact(words(vendor))
    if not theirs or not manufacturer:
        return False
    brand = vendor_name(manufacturer)
    if brand and _compact(words(brand)) == theirs:
        return True
    mine = [w for w in words(manufacturer) if w not in _LEGAL_WORDS and len(w) >= 3]
    return theirs in mine or theirs == _compact(mine)


def model_fit(product: str, model: str | None) -> float:
    """How well a CPE product name fits a model, on whole words only.

    1.0 same name; 0.8 the model is part of the product name ("Hue Bridge"
    in hue_bridge_v2); 0.7 the product name is part of the model ("Deco M5
    v2" for deco_m5). Anything looser (shared words, "cam_1" in "cam_10")
    does not count."""
    model_words = words(model)
    product_words = words(product)
    if not model_words or not product_words:
        return 0.0
    if _compact(model_words) == _compact(product_words):
        return 1.0
    if _run_in(model_words, product_words):
        return 0.8
    if _run_in(product_words, model_words) and len(_compact(product_words)) >= 4:
        return 0.7
    return 0.0


def score_cpe(base: str, manufacturer: str | None, model: str | None) -> float:
    """How well a CPE product fits a manufacturer + model (0 = not at all).

    The model must fit (see model_fit); a vendor that is the manufacturer
    adds 0.3."""
    vendor, product = _family(base)
    fit = model_fit(product, model)
    if fit == 0:
        return 0.0
    return round(fit + (0.3 if vendor_fits(vendor, manufacturer) else 0.0), 2)


def _self_named(base: str) -> bool:
    """Products named after their maker (opnsense:opnsense)."""
    vendor, product = _family(base)
    return _compact(words(vendor)) == _compact(words(product))


def pick_cpe(
    bases: dict[str, str], manufacturer: str | None, model: str | None
) -> tuple[str | None, list[dict[str, Any]]]:
    """The best fitting CPE product, or None plus candidates to choose from.

    Rather no product than a wrong one. A product is chosen only when
    - its vendor is the manufacturer and the model fits (score >= 1.0), or
    - the vendor is not the manufacturer, but the model is exactly the
      product and the product carries its maker's name (OPNsense by
      Deciso: opnsense:opnsense);
    and no other product fits as well. Candidates offered to pick from
    must fit the model and, unless the model is exactly the product name,
    come from the manufacturer. Of one family the firmware ("o") is
    preferred, then the application ("a"), then the hardware ("h")."""
    families: dict[tuple[str, str], list[str]] = {}
    for base in bases:
        families.setdefault(_family(base), []).append(base)
    order = {"o": 0, "a": 1, "h": 2}
    ranked: list[tuple[float, str]] = []
    for members in families.values():
        members.sort(key=lambda b: order.get(b.split(":")[2], 3))
        base = members[0]
        score = score_cpe(base, manufacturer, model)
        vendor_ok = vendor_fits(_family(base)[0], manufacturer)
        # Another maker's product only when its name is exactly the model,
        # or it carries its maker's name and the model fits.
        exact_or_self = score >= 1.0 or (score >= 0.7 and _self_named(base))
        if (vendor_ok and score > 0) or exact_or_self:
            ranked.append((score, base))
    ranked.sort(key=lambda r: (-r[0], r[1]))
    if ranked:
        best_score, best = ranked[0]
        vendor_ok = vendor_fits(_family(best)[0], manufacturer)
        sure = (vendor_ok and best_score >= 1.0) or (
            not vendor_ok and best_score == 1.0 and _self_named(best)
        )
        alone = len(ranked) == 1 or best_score - ranked[1][0] >= 0.2
        if sure and alone:
            return best, []
    return None, [
        {"cpe": b, "title": bases[b], "score": s} for s, b in ranked[:MAX_CANDIDATES]
    ]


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
    """Whether an NVD cpeMatch criterion covers this version.

    ALL_VERSIONS (version unknown) only matches criteria for all versions."""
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
    if version == ALL_VERSIONS:
        return crit_version == "*" and not has_range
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
        self._retry_not_found = False
        self._skipped: str | None = None
        self._key_rejected = False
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
    def async_start(self, retry_not_found: bool = False) -> None:
        """Start a check in the background (no-op when one is running).

        retry_not_found: search again for products not found before (a
        check started by hand), instead of waiting for the cache to expire."""
        if not self.running:
            self._retry_not_found = retry_not_found
            self._task = self.hass.async_create_background_task(
                self.async_run(), f"{DOMAIN}_cve_check"
            )

    # --- Manual product names --------------------------------------------------

    @callback
    async def async_search(
        self, query: str, ci_id: str | None = None
    ) -> dict[str, Any]:
        """Search NVD products by hand: words, or a CPE pattern.

        Words: every word must be in the product's name (NVD
        ``keywordSearch``). A pattern starting with ``cpe:2.3:`` may use
        ``*`` for any value, e.g. ``cpe:2.3:h:tp-link:deco_*`` (NVD
        ``cpeMatchString``). Results are products without version, best
        fitting first when a CI is given. Only the query is sent."""
        query = " ".join(query.split())
        if not query:
            raise ValueError("Empty search")
        if query.lower().startswith("cpe:2.3:"):
            parts = query.split(":")
            if len(parts) < 4 or parts[2] not in ("a", "h", "o", "*"):
                raise ValueError(
                    "A CPE pattern looks like cpe:2.3:<a|h|o>:<vendor>:<product>"
                )
            # The NVD wants all 13 fields; missing ones mean "any".
            parts += ["*"] * (13 - len(parts))
            params: dict[str, Any] = {"cpeMatchString": ":".join(parts[:13])}
            how = "cpe"
        else:
            params = {"keywordSearch": query}
            how = "words"
        params["resultsPerPage"] = 500
        session = async_get_clientsession(self.hass)
        try:
            data = await self._get(session, NVD_CPES, params)
        except NvdError as err:
            raise ValueError(str(err)) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ValueError(f"NVD not reachable: {err}") from err
        bases: dict[str, str] = {}
        for product in (data or {}).get("products", []):
            cpe = product.get("cpe", {})
            if cpe.get("deprecated"):
                continue
            base = cpe_base(cpe.get("cpeName", ""))
            if base and base not in bases:
                title = next(
                    (
                        t["title"]
                        for t in cpe.get("titles", [])
                        if t.get("lang") == "en"
                    ),
                    base,
                )
                bases[base] = re.sub(r"\s+v?\d+(\.\d+)+.*$", "", title)
        ci = self.inventory.cis.get(ci_id) if ci_id else None
        results = [
            {
                "cpe": base,
                "title": title,
                "score": round(score_cpe(base, ci.manufacturer, ci.model), 2)
                if ci is not None
                else None,
            }
            for base, title in bases.items()
        ]
        results.sort(key=lambda r: (-(r["score"] or 0), r["cpe"]))
        return {
            "query": query,
            "how": how,
            "total": (data or {}).get("totalResults", len(results)),
            "results": results[:50],
        }

    def async_set_cpe(
        self, ci_id: str, cpe: str | None, not_applicable: bool = False
    ) -> None:
        """Set (or clear) the CPE product of a CI by hand.

        ``not_applicable`` marks a CI as having no product to check (a
        generic or home-made device): no search, no CVEs, until cleared.
        """
        if not_applicable:
            self._data["manual"][ci_id] = NOT_APPLICABLE
        elif cpe:
            base = cpe_base(cpe)
            if base is None:
                raise ValueError(f"Not a valid CPE 2.3 name: {cpe}")
            self._data["manual"][ci_id] = base
        else:
            self._data["manual"].pop(ci_id, None)
        self._store.async_delay_save(lambda: self._data, 5)
        async_dispatcher_send(self.hass, SIGNAL_CVE_UPDATED)

    # --- Results ---------------------------------------------------------------

    def _checkable(self) -> list[Any]:
        return [
            ci
            for ci in self.inventory.cis.values()
            if not (
                ci.disabled
                or ci.stale
                # A VM or container is a slot, not a product: the software in
                # it is checked as its own item.
                or ci.ci_class
                in (
                    CLASS_SERVICE,
                    CLASS_VIRTUAL_MACHINE,
                    CLASS_CONTAINER,
                    CLASS_FILE_SYSTEM,
                    CLASS_BUSINESS_SERVICE,
                )
            )
        ]

    @staticmethod
    def _applicable(ci: Any) -> bool:
        """Whether a CVE check makes sense: the device has firmware that HA
        knows of, or is on the network. A tag or sensor with neither (a
        Bluetooth tracker, a battery sensor) has nothing to check."""
        if ci.firmware or ci.ip_addresses or ci.present_in_network:
            return True
        if ci.transport in ("wifi", "ethernet", "thread"):
            return True
        return any(i.kind == "mac" for i in ci.interfaces)

    @staticmethod
    def _lookup_key(ci: Any) -> str | None:
        """Cache key of the product search for a CI (None: no model)."""
        if not words(ci.model) or is_generic_model(ci.model):
            return None
        return f"{ci.manufacturer or ''}|{ci.model}".strip().lower()

    def _entry(self, key: str) -> dict[str, Any]:
        entry = self._data["cpes"].get(key) or {}
        return entry if entry.get("v") == LOOKUP_VERSION else {}

    def _candidates(self) -> dict[str, tuple[str | None, str, str]]:
        """CI id -> (CPE base or None, version, lookup key) for checkable CIs.

        The version is ALL_VERSIONS when the firmware version is unknown."""
        result: dict[str, tuple[str | None, str, str]] = {}
        for ci in self._checkable():
            version = normalize_version(ci.firmware) or ALL_VERSIONS
            manual = self._data["manual"].get(ci.ci_id)
            if manual == NOT_APPLICABLE:
                continue
            if manual:
                result[ci.ci_id] = (manual, version, "")
                continue
            if not self._applicable(ci) or (key := self._lookup_key(ci)) is None:
                continue
            result[ci.ci_id] = (self._entry(key).get("cpe"), version, key)
        return result

    def findings(self) -> dict[str, dict[str, Any]]:
        """CI id -> matching CVEs (ranked), with CPE, version and severity."""
        out: dict[str, dict[str, Any]] = {}
        kev = set(self._data["kev"].get("ids", []))
        epss = self._data["epss"]
        for ci_id, (base, version, _key) in self._candidates().items():
            if not base:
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
                for c in product.get("cves", [])
                if version in c.get("versions", {}).get("hit", [])
            ]
            if not cves:
                continue
            cves = [
                {k: v for k, v in c.items() if k != "versions"}
                for c in sorted(cves, key=_rank)
            ]
            out[ci_id] = {
                "cpe": base if version == ALL_VERSIONS else f"{base}:{version}",
                "version": None if version == ALL_VERSIONS else version,
                "all_versions_only": version == ALL_VERSIONS,
                "cves": cves,
                "severity": problem_severity(cves),
                "since": self._data["since"].get(ci_id) or dt_util.utcnow().isoformat(),
            }
        return out

    def status(self) -> dict[str, Any]:
        """Per CI: CPE (and where it came from), why none, candidates, CVEs.

        state: manual | auto | ambiguous (pick a candidate) | not_found |
        pending (not searched yet) | no_model (nothing to search with) |
        not_applicable (no firmware and not on the network) | excluded (the
        user marked it as not applicable)."""
        found = self.findings()
        candidates = self._candidates()
        items: dict[str, Any] = {}
        for ci in self._checkable():
            ci_id = ci.ci_id
            if self._data["manual"].get(ci_id) == NOT_APPLICABLE:
                items[ci_id] = {"cpe": None, "source": "manual", "state": "excluded"}
                continue
            if ci_id not in candidates:
                state = "no_model" if self._applicable(ci) else "not_applicable"
                items[ci_id] = {"cpe": None, "source": None, "state": state}
                continue
            base, version, key = candidates[ci_id]
            entry = self._entry(key) if key else {}
            if not key:
                state = "manual"
            elif base:
                state = "auto"
            elif not entry:
                state = "pending"
            elif entry.get("candidates"):
                state = "ambiguous"
            else:
                state = "not_found"
            items[ci_id] = {
                "cpe": base,
                "source": "manual" if not key else ("auto" if base else None),
                "state": state,
                "searched": entry.get("terms", []),
                "candidates": entry.get("candidates", []) if not base else [],
                "version": None if version == ALL_VERSIONS else version,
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
        self._skipped = None
        self._key_rejected = False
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
        self.last_error = (
            self.last_error
            or self._skipped
            or (ERROR_API_KEY if self._key_rejected else None)
        )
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
        use_key = bool(self.api_key) and not self._key_rejected
        if url.startswith("https://services.nvd.nist.gov"):
            delay = DELAY_WITH_KEY if use_key else DELAY_NO_KEY
            wait = self._last_request + delay - self.hass.loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request = self.hass.loop.time()
            if use_key:
                headers["apiKey"] = self.api_key
        async with session.get(
            url, params=params, headers=headers, timeout=TIMEOUT
        ) as resp:
            nvd = url.startswith("https://services.nvd.nist.gov")
            if nvd and resp.status >= 400:
                # The NVD explains errors in a "message" header, e.g.
                # "Invalid apiKey." (with status 404, like a bad request).
                message = (resp.headers.get("message") or "").strip()
                if "apikey" in message.lower().replace(" ", ""):
                    if not use_key:
                        raise NvdError(ERROR_API_KEY)
                    # Go on without the key (slower) rather than stop.
                    _LOGGER.warning(
                        "NVD refused the API key (%s); checking without it", message
                    )
                    self._key_rejected = True
                    return await self._get(session, url, params)
                if resp.status in (403, 429, 503):
                    raise NvdError(ERROR_RATE_LIMIT)
                endpoint = url.rstrip("/").split("/")[-2]
                raise NvdError(
                    f"NVD {endpoint} HTTP {resp.status}: {message or resp.reason}"
                )
            if resp.status == 404:
                return {}
            resp.raise_for_status()
            return await resp.json(content_type=None)

    def _soft_error(self, err: NvdError) -> None:
        """One NVD request failed: skip it, unless the key or limit is the
        cause (those stop the whole check)."""
        if str(err) in (ERROR_API_KEY, ERROR_RATE_LIMIT):
            raise err
        _LOGGER.warning("NVD request skipped: %s", err)
        self._skipped = self._skipped or str(err)

    async def _lookup_products(
        self, session: aiohttp.ClientSession, now: datetime
    ) -> None:
        """Find the CPE product for each manufacturer + model (cached).

        Only the search words (brand and model) are sent to the NVD."""
        wanted: dict[str, Any] = {}
        for ci in self._checkable():
            if ci.ci_id in self._data["manual"]:
                continue
            if not self._applicable(ci):
                continue
            if (key := self._lookup_key(ci)) is not None:
                wanted.setdefault(key, ci)
        for key in sorted(wanted):
            entry = self._entry(key)
            if entry:
                age = now - dt_util.parse_datetime(entry["at"])
                days = CPE_CACHE_DAYS if entry.get("cpe") else NOT_FOUND_CACHE_DAYS
                retry = self._retry_not_found and not entry.get("cpe")
                if age < timedelta(days=days) and not retry:
                    continue
            ci = wanted[key]
            bases: dict[str, str] = {}
            terms: list[str] = []
            chosen, candidates = None, []
            for term, model, shortened in search_plan(ci.manufacturer, ci.model):
                if shortened and candidates:
                    break  # the full model gave something to choose from
                if shortened:
                    bases = {}  # score only what the shorter words found
                terms.append(term)
                try:
                    data = await self._get(
                        session,
                        NVD_CPES,
                        {"keywordSearch": term, "resultsPerPage": 200},
                    )
                except NvdError as err:
                    self._soft_error(err)
                    continue
                for product in data.get("products", []):
                    cpe = product.get("cpe", {})
                    if cpe.get("deprecated"):
                        continue
                    base = cpe_base(cpe.get("cpeName", ""))
                    if base and base not in bases:
                        title = next(
                            (
                                t["title"]
                                for t in cpe.get("titles", [])
                                if t.get("lang") == "en"
                            ),
                            base,
                        )
                        # Titles name a version; the product is what counts.
                        bases[base] = re.sub(r"\s+v?\d+(\.\d+)+.*$", "", title)
                chosen, candidates = pick_cpe(bases, ci.manufacturer, model)
                if shortened and chosen:
                    # Only a guess on part of the model: let the user pick.
                    candidates = [
                        {"cpe": chosen, "title": bases[chosen], "score": None}
                    ]
                    chosen = None
                if chosen or (shortened and candidates):
                    break
            self._data["cpes"][key] = {
                "v": LOOKUP_VERSION,
                "cpe": chosen,
                "candidates": candidates,
                "terms": terms,
                "at": now.isoformat(),
            }
            self._store.async_delay_save(lambda: self._data, 30)

    async def _fetch_cves(self, session: aiohttp.ClientSession, now: datetime) -> None:
        """CVEs per product (cached); matched against the versions in use."""
        versions: dict[str, set[str]] = {}
        for base, version, _key in self._candidates().values():
            if base:
                versions.setdefault(base, set()).add(version)
        for base, wanted in versions.items():
            product = self._data["products"].get(base)
            fresh = product and now - dt_util.parse_datetime(product["at"]) < CVE_CACHE
            if not fresh:
                records: list[dict[str, Any]] = []
                start = 0
                try:
                    while True:
                        data = await self._get(
                            session,
                            NVD_CVES,
                            {
                                # Any version; matched locally below.
                                "virtualMatchString": f"{base}:*:*:*:*:*:*:*:*",
                                "startIndex": start,
                                "resultsPerPage": 2000,
                            },
                        )
                        batch = [v["cve"] for v in data.get("vulnerabilities", [])]
                        records += [
                            r for r in batch if r.get("vulnStatus") != "Rejected"
                        ]
                        start += len(batch)
                        if not batch or start >= data.get("totalResults", 0):
                            break
                except NvdError as err:
                    self._soft_error(err)
                    continue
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
