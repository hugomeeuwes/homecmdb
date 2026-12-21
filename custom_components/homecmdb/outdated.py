"""Newer Docker images and end of support, looked up online (opt-in).

Two daily checks, each its own module switch because both contact the
internet:

* **Docker images**: for every container, the registry is asked which image
  its tag (e.g. ``nginx:1.27`` or ``immich-server:release``) points to now.
  That digest is compared with the local image id. A HEAD request (free on
  Docker Hub) comes first; the manifest is only fetched when the tag moved,
  so the anonymous pull limits are not used up. Anonymous registry tokens
  are requested the standard way (``WWW-Authenticate: Bearer``), so Docker
  Hub, GitHub (ghcr.io), Quay, lscr.io and other public registries work.
  Images pinned by digest or built locally are skipped.
* **End of support**: product life cycles from endoflife.date (open data).
  A CI matches a product by its container image, model or name (no list of
  devices: the product list is fetched), and a release cycle must match its
  version, so a match is never a guess. The end-of-support date fills the
  existing "end of life" field unless it was entered by hand; the existing
  ``end_of_life`` rule then warns.

Nothing is sent but image and product names.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SOURCE_MANUAL
from .models import ConfigurationItem
from .vendor_firmware import cache_key, pending_update, source_for

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.outdated"
STORAGE_VERSION = 1
START_DELAY = 300  # seconds after start
CHECK_INTERVAL = timedelta(hours=24)
PRODUCTS_MAX_AGE = timedelta(days=7)
TIMEOUT = aiohttp.ClientTimeout(total=20)
EOL_API = "https://endoflife.date/api/v1"
SOURCE_EOL = "endoflife.date"
UPDATE_SOURCE = "image"
FIRMWARE_SOURCE = "vendor_firmware"
FIRMWARE_PAUSE = 2  # seconds between download pages, to be polite

DOCKER_HUB = "registry-1.docker.io"
MANIFEST_TYPES = (
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, "
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)

#: Image names that differ from the endoflife.date product name.
PRODUCT_ALIASES = {
    "postgres": "postgresql",
    "node": "nodejs",
    "mongo": "mongodb",
    "httpd": "apache-http-server",
    "eclipse-mosquitto": "mosquitto",
    "homeassistant": "home-assistant",
    "home-assistant-core": "home-assistant",
    "pve": "proxmox-ve",
}
#: Dropped from the end of a name to find the product ("immich-server").
_SUFFIXES = ("-server", "-core", "-app", "-web", "-ce", "-oss")


# --- Docker images ----------------------------------------------------------


def image_reference(ref: str | None) -> tuple[str, str, str] | None:
    """ "nginx:1.27" -> ("registry-1.docker.io", "library/nginx", "1.27").

    None for images pinned by digest or given by id (nothing to compare).
    """
    ref = str(ref or "").strip()
    if not ref or "@" in ref or ref.startswith("sha256:"):
        return None
    head, _, last = ref.rpartition("/")
    tag = "latest"
    if ":" in last:
        last, tag = last.split(":", 1)
    path = f"{head}/{last}" if head else last
    first, _, rest = path.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        registry, repo = first, rest
    else:
        registry, repo = DOCKER_HUB, path
        if "/" not in repo:
            repo = f"library/{repo}"
    if registry in ("docker.io", "index.docker.io"):
        registry = DOCKER_HUB
    return registry, repo, tag


def _bearer_params(header: str) -> dict[str, str]:
    """realm/service/scope of a ``WWW-Authenticate: Bearer ...`` header."""
    if not header.lower().startswith("bearer "):
        return {}
    return dict(re.findall(r'(\w+)="([^"]*)"', header[7:]))


def pick_platform(index: dict[str, Any], platform: str | None) -> str | None:
    """Digest of the manifest for this platform in an image index."""
    want_os, _, arch = (platform or "linux/amd64").partition("/")
    want_arch, _, want_variant = arch.partition("/")
    fallback = None
    for item in index.get("manifests") or []:
        plat = item.get("platform") or {}
        if plat.get("os") != want_os or plat.get("architecture") != want_arch:
            continue
        if not want_variant or plat.get("variant") in (None, want_variant):
            return item.get("digest")
        fallback = fallback or item.get("digest")
    return fallback


class RegistryClient:
    """Anonymous, read-only access to public container registries."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialise."""
        self.session = session
        self._tokens: dict[tuple[str, str], str] = {}

    async def _request(
        self, method: str, registry: str, repo: str, ref: str
    ) -> tuple[int, dict[str, str], Any]:
        url = f"https://{registry}/v2/{repo}/manifests/{ref}"
        for attempt in range(2):
            headers = {"Accept": MANIFEST_TYPES}
            if token := self._tokens.get((registry, repo)):
                headers["Authorization"] = f"Bearer {token}"
            async with self.session.request(
                method, url, headers=headers, timeout=TIMEOUT
            ) as resp:
                if resp.status == 401 and attempt == 0:
                    params = _bearer_params(resp.headers.get("WWW-Authenticate", ""))
                    if not params.get("realm"):
                        return resp.status, {}, None
                    await self._fetch_token(registry, repo, params)
                    continue
                body = (
                    await resp.json(content_type=None)
                    if method == "GET" and resp.status == 200
                    else None
                )
                return resp.status, dict(resp.headers), body
        return 401, {}, None

    async def _fetch_token(
        self, registry: str, repo: str, params: dict[str, str]
    ) -> None:
        query = {"scope": params.get("scope") or f"repository:{repo}:pull"}
        if params.get("service"):
            query["service"] = params["service"]
        async with self.session.get(
            params["realm"], params=query, timeout=TIMEOUT
        ) as resp:
            data = await resp.json(content_type=None) if resp.status == 200 else {}
        token = (data or {}).get("token") or (data or {}).get("access_token")
        if token:
            self._tokens[(registry, repo)] = token

    async def tag_digest(self, registry: str, repo: str, tag: str) -> str | None:
        """Digest the tag points to now (HEAD; does not count as a pull)."""
        status, headers, _ = await self._request("HEAD", registry, repo, tag)
        if status != 200:
            return None
        return {k.lower(): v for k, v in headers.items()}.get("docker-content-digest")

    async def platform_digests(
        self, registry: str, repo: str, tag: str, platform: str | None
    ) -> set[str]:
        """Every digest a current local image could carry: the index, the
        platform's manifest and its config (= the classic image id)."""
        status, headers, body = await self._request("GET", registry, repo, tag)
        if status != 200 or not isinstance(body, dict):
            return set()
        found = set()
        if digest := {k.lower(): v for k, v in headers.items()}.get(
            "docker-content-digest"
        ):
            found.add(digest)
        if body.get("manifests"):
            digest = pick_platform(body, platform)
            if not digest:
                return found
            found.add(digest)
            status, _, body = await self._request("GET", registry, repo, digest)
            if status != 200 or not isinstance(body, dict):
                return found
        if config := (body.get("config") or {}).get("digest"):
            found.add(config)
        return found


# --- End of support ----------------------------------------------------------


def slug(text: str | None) -> str:
    """ "Proxmox VE" -> "proxmox-ve"."""
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def product_candidates(ci: ConfigurationItem) -> list[str]:
    """Names this CI could have on endoflife.date, most specific first."""
    names: list[str] = []
    image = (ci.container or {}).get("image")
    if image:
        names.append(str(image).rsplit("/", 1)[-1])
    names.extend(
        n
        for n in (
            ci.model,
            f"{ci.manufacturer} {ci.model}" if ci.manufacturer and ci.model else None,
            ci.name if not image else None,
        )
        if n
    )
    found: list[str] = []
    for name in names:
        base = slug(name)
        options = [base]
        for suffix in _SUFFIXES:
            if base.endswith(suffix):
                options.append(base[: -len(suffix)])
        for option in options:
            option = PRODUCT_ALIASES.get(option, option)
            if option and option not in found:
                found.append(option)
    return found


def version_of(ci: ConfigurationItem) -> str | None:
    """The version to match a release cycle with."""
    # Containers: the image version label, else the tag (see docker.py).
    version = ci.firmware or (ci.container or {}).get("tag")
    if not version:
        return None
    match = re.search(r"\d+(?:\.\d+)*", str(version))
    return match.group(0) if match else None


def match_release(
    releases: list[dict[str, Any]], version: str
) -> dict[str, Any] | None:
    """The release cycle a version belongs to: the longest matching prefix."""
    best = None
    for release in releases:
        name = str(release.get("name") or release.get("cycle") or "")
        if not name:
            continue
        if (version == name or version.startswith(f"{name}.")) and (
            best is None or len(name) > len(best[0])
        ):
            best = (name, release)
    return best[1] if best else None


def support_info(product: str, release: dict[str, Any]) -> dict[str, Any]:
    """What is kept on the CI (CI.support)."""
    eol = release.get("eolFrom", release.get("eol"))
    latest = release.get("latest") or {}
    return {
        "product": product,
        "release": release.get("name") or release.get("cycle"),
        "eol": eol if isinstance(eol, str) else None,
        "is_eol": bool(release.get("isEol", eol is True)),
        "maintained": release.get("isMaintained"),
        "latest": latest.get("name") if isinstance(latest, dict) else latest,
        "link": f"https://endoflife.date/{product}",
    }


# --- Checker -----------------------------------------------------------------


class OutdatedChecker:
    """Runs both checks daily and applies the results on every rebuild."""

    def __init__(
        self,
        hass: HomeAssistant,
        inventory: Any,
        *,
        images: bool,
        eol: bool,
        firmware: bool = False,
    ) -> None:
        """Initialise."""
        self.hass = hass
        self.inventory = inventory
        self.images_enabled = images
        self.eol_enabled = eol
        self.firmware_enabled = firmware
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        # "<registry>/<repo>:<tag>|<platform>" -> {"tag_digest", "digests", "at"}
        self.images: dict[str, dict[str, Any]] = {}
        self.products: list[str] = []
        self.products_at: str | None = None
        # product -> {"releases": [...], "at"}
        self.releases: dict[str, dict[str, Any]] = {}
        # "<source>:<page key>" -> {"latest", "title", "url", "at"} or {"error"}
        self.firmware: dict[str, dict[str, Any]] = {}
        self.last_run: str | None = None
        self.running = False
        self._unsubs: list[Callable[[], None]] = []
        self._task: asyncio.Task | None = None
        self.session = async_get_clientsession(hass)

    async def async_setup(self) -> None:
        """Load the cache and schedule the checks."""
        data = await self._store.async_load() or {}
        self.images = data.get("images", {})
        self.products = data.get("products", [])
        self.products_at = data.get("products_at")
        self.releases = data.get("releases", {})
        self.firmware = data.get("firmware", {})
        self.last_run = data.get("last_run")
        self._unsubs.append(async_call_later(self.hass, START_DELAY, self._on_timer))
        self._unsubs.append(
            async_track_time_interval(self.hass, self._on_timer, CHECK_INTERVAL)
        )

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self.async_start()

    @callback
    def async_start(self) -> None:
        """Start a check in the background (once at a time)."""
        if self._task is None or self._task.done():
            self._task = self.hass.async_create_background_task(
                self.async_check(), f"{DOMAIN} image and support check"
            )

    @callback
    def async_shutdown(self) -> None:
        """Stop timers and a running check."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {
                "images": self.images,
                "products": self.products,
                "products_at": self.products_at,
                "releases": self.releases,
                "firmware": self.firmware,
                "last_run": self.last_run,
            },
            5,
        )

    async def async_check(self) -> None:
        """Both checks, then a rebuild so the results show."""
        self.running = True
        try:
            if self.images_enabled:
                await self._check_images()
            if self.eol_enabled:
                await self._check_support()
            if self.firmware_enabled:
                await self._check_firmware()
        finally:
            self.running = False
        self.last_run = dt_util.utcnow().isoformat()
        self._save()
        self.inventory.async_connection_updated()

    # Images ---------------------------------------------------------------

    def _image_keys(self) -> dict[str, tuple[str, str, str, str | None]]:
        keys = {}
        for ci in self.inventory.cis.values():
            info = ci.container or {}
            parsed = image_reference(info.get("image_ref"))
            if parsed is None or not info.get("image_id"):
                continue
            registry, repo, tag = parsed
            platform = info.get("platform")
            keys[f"{registry}/{repo}:{tag}|{platform or ''}"] = (
                registry,
                repo,
                tag,
                platform,
            )
        return keys

    async def _check_images(self) -> None:
        client = RegistryClient(self.session)
        keys = self._image_keys()
        for key in [k for k in self.images if k not in keys]:
            del self.images[key]
        now = dt_util.utcnow().isoformat()
        for key, (registry, repo, tag, platform) in keys.items():
            try:
                digest = await client.tag_digest(registry, repo, tag)
                if digest is None:
                    self.images[key] = {"error": "not_found", "at": now}
                    continue
                old = self.images.get(key) or {}
                if old.get("tag_digest") == digest and old.get("digests"):
                    old["at"] = now
                    continue
                digests = await client.platform_digests(registry, repo, tag, platform)
                self.images[key] = {
                    "tag_digest": digest,
                    "digests": sorted(digests),
                    "at": now,
                }
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Image check %s failed: %s", key, err)

    def image_status(self, ci: ConfigurationItem) -> dict[str, Any] | None:
        """{"outdated", "latest"} for a container CI, None if unknown."""
        info = ci.container or {}
        parsed = image_reference(info.get("image_ref"))
        if parsed is None or not info.get("image_id"):
            return None
        registry, repo, tag = parsed
        result = self.images.get(
            f"{registry}/{repo}:{tag}|{info.get('platform') or ''}"
        )
        if not result or not result.get("digests"):
            return None
        return {
            "outdated": info["image_id"] not in result["digests"],
            "latest": result["tag_digest"],
            "tag": tag,
        }

    # End of support ---------------------------------------------------------

    async def _get(self, path: str) -> Any:
        async with self.session.get(f"{EOL_API}{path}", timeout=TIMEOUT) as resp:
            if resp.status != 200:
                return None
            return (await resp.json(content_type=None) or {}).get("result")

    async def _check_support(self) -> None:
        now = dt_util.utcnow()
        try:
            stale = (
                not self.products_at
                or now - datetime.fromisoformat(self.products_at) > PRODUCTS_MAX_AGE
            )
            if stale or not self.products:
                rows = await self._get("/products")
                if isinstance(rows, list):
                    names = set()
                    for row in rows:
                        if isinstance(row, dict) and row.get("name"):
                            names.add(str(row["name"]))
                            names.update(str(a) for a in row.get("aliases") or [])
                    self.products = sorted(names)
                    self.products_at = now.isoformat()
            wanted = {
                product
                for ci in self.inventory.cis.values()
                if version_of(ci)
                for product in self._products_of(ci)[:1]
            }
            for product in wanted:
                data = await self._get(f"/products/{product}")
                if isinstance(data, dict):
                    self.releases[product] = {
                        "releases": [
                            {
                                k: r.get(k)
                                for k in (
                                    "name",
                                    "eolFrom",
                                    "isEol",
                                    "isMaintained",
                                    "latest",
                                )
                            }
                            for r in data.get("releases") or []
                            if isinstance(r, dict)
                        ],
                        "at": now.isoformat(),
                    }
            for product in [p for p in self.releases if p not in wanted]:
                del self.releases[product]
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("endoflife.date check failed: %s", err)

    def _products_of(self, ci: ConfigurationItem) -> list[str]:
        known = set(self.products)
        return [p for p in product_candidates(ci) if p in known]

    def support_status(self, ci: ConfigurationItem) -> dict[str, Any] | None:
        """Matching release cycle of this CI, if any."""
        version = version_of(ci)
        if not version:
            return None
        for product in self._products_of(ci):
            releases = (self.releases.get(product) or {}).get("releases")
            if releases and (release := match_release(releases, version)):
                return support_info(product, release)
        return None

    # Firmware at the manufacturer -------------------------------------------

    async def _check_firmware(self) -> None:
        wanted = {}
        for ci in self.inventory.cis.values():
            if (found := source_for(ci)) is not None:
                wanted[cache_key(*found)] = found
        for key in [k for k in self.firmware if k not in wanted]:
            del self.firmware[key]
        now = dt_util.utcnow().isoformat()
        for number, (key, (source, page_key)) in enumerate(sorted(wanted.items())):
            if number:
                await asyncio.sleep(FIRMWARE_PAUSE)
            url = source.page_url(page_key)
            try:
                async with self.session.get(url, timeout=TIMEOUT) as resp:
                    if resp.status != 200:
                        self.firmware[key] = {"error": f"http_{resp.status}", "at": now}
                        continue
                    page = await resp.text(errors="replace")
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Firmware page %s failed: %s", url, err)
                continue
            release = source.latest(page_key, page)
            self.firmware[key] = (
                {
                    "latest": release.version,
                    "title": release.title,
                    "url": url,
                    "at": now,
                }
                if release
                else {"error": "not_listed", "url": url, "at": now}
            )

    def firmware_status(self, ci: ConfigurationItem) -> dict[str, Any] | None:
        """Pending update from the manufacturer's page, if newer."""
        found = source_for(ci)
        if found is None:
            return None
        result = self.firmware.get(cache_key(*found))
        return pending_update(ci, *found, result) if result else None

    # Applied on every rebuild ---------------------------------------------

    @callback
    def async_apply(self, cis: dict[str, ConfigurationItem]) -> None:
        """Pending image updates and support dates onto the CIs."""
        for ci in cis.values():
            if self.images_enabled and ci.container:
                ci.pending_updates = [
                    u for u in ci.pending_updates if u.get("source") != UPDATE_SOURCE
                ]
                status = self.image_status(ci)
                if status and status["outdated"]:
                    ci.pending_updates.append(
                        {
                            "source": UPDATE_SOURCE,
                            "title": f"{ci.container.get('image')}:{status['tag']}",
                            "installed": ci.firmware or status["tag"],
                            "latest": str(status["latest"])[:19],
                        }
                    )
            if self.firmware_enabled:
                ci.pending_updates = [
                    u for u in ci.pending_updates if u.get("source") != FIRMWARE_SOURCE
                ]
                if update := self.firmware_status(ci):
                    ci.pending_updates.append(update)
            if not self.eol_enabled:
                continue
            info = self.support_status(ci)
            ci.support = info or {}
            if (
                info
                and info["eol"]
                and ci.sources.get("end_of_life") != SOURCE_MANUAL
                and _is_date(info["eol"])
            ):
                ci.end_of_life = info["eol"]
                ci.sources["end_of_life"] = SOURCE_EOL

    def status(self) -> dict[str, Any]:
        """For the panel."""
        return {
            "images": self.images_enabled,
            "eol": self.eol_enabled,
            "firmware": self.firmware_enabled,
            "running": self.running,
            "last_run": self.last_run,
        }


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
