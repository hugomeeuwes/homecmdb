"""Newest firmware per model, looked up at the manufacturer (opt-in).

Devices without an update entity in Home Assistant (e.g. TP-Link Easy Smart
switches) still report their model, hardware version and firmware. A
*vendor source* turns such a CI into the manufacturer's public download page
for that model and hardware version, and reads the firmware releases listed
there. A release only counts when model and hardware version match exactly
and its version is higher than the installed one, so nothing is guessed.

Sources are generic per manufacturer, never per device: add a subclass of
``VendorFirmwareSource`` to ``SOURCES`` for another brand.

Nothing is sent but the model name (it is part of the page address).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any

from .models import ConfigurationItem

_BUILD = re.compile(r"build\s*(\d{8})", re.IGNORECASE)
_NUMBERS = re.compile(r"(\d+(?:\.\d+)+)")
_HW_MAJOR = re.compile(r"(?:^|[\sVv_])(\d+)(?:\.\d+)*\s*$")


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def version_key(version: str | None) -> tuple[tuple[int, ...], str] | None:
    """(numbers, build date) of "1.0.0 Build 20230218 Rel.40771", or None."""
    if not version:
        return None
    numbers = _NUMBERS.search(version)
    if numbers is None:
        return None
    build = _BUILD.search(version)
    return (
        tuple(int(n) for n in numbers.group(1).split(".")),
        build.group(1) if build else "",
    )


def is_newer(latest: str | None, installed: str | None) -> bool:
    """True only if both versions can be read and latest is higher."""
    new, old = version_key(latest), version_key(installed)
    if new is None or old is None:
        return False
    if new[0] != old[0]:
        return new[0] > old[0]
    # Same version number: a later build is newer (only if both have one).
    return bool(new[1] and old[1]) and new[1] > old[1]


def hardware_major(hardware: str | None) -> str | None:
    """ "6" of "TL-SG108E 6.0", "V6", "6.40" or "6"; None if unclear."""
    if not hardware:
        return None
    match = _HW_MAJOR.search(hardware.strip())
    return match.group(1) if match else None


@dataclass
class FirmwareRelease:
    """One firmware file on a download page."""

    version: str
    title: str


class VendorFirmwareSource:
    """Download pages of one manufacturer."""

    name = ""
    manufacturers: tuple[str, ...] = ()

    def handles(self, ci: ConfigurationItem) -> bool:
        """Does this CI come from this manufacturer?"""
        maker = _norm(ci.manufacturer)
        return bool(maker) and any(m in maker for m in self.manufacturers)

    def lookup_key(self, ci: ConfigurationItem) -> str | None:
        """Stable key of the page to read for this CI, None if not possible."""
        raise NotImplementedError

    def page_url(self, key: str) -> str:
        """Address of the download page."""
        raise NotImplementedError

    def parse(self, key: str, page: str) -> list[FirmwareRelease]:
        """Firmware releases on the page that fit the key."""
        raise NotImplementedError

    def latest(self, key: str, page: str) -> FirmwareRelease | None:
        """Highest version on the page that fits the key."""
        best: FirmwareRelease | None = None
        for release in self.parse(key, page):
            if version_key(release.version) is None:
                continue
            if best is None or is_newer(release.version, best.version):
                best = release
        return best


class TplinkFirmwareSource(VendorFirmwareSource):
    """tp-link.com support pages: /en/support/download/<model>/v<hw>/.

    Firmware titles look like "TL-SG108E(UN)_V6.40_1.0.0 Build 20250710":
    model, region, hardware version, firmware version. The page of hardware
    version 6 also lists files for 6.x revisions; only the major number has
    to match, as TP-Link's own notes say ("For TL-SG108E v6.0, v6.6, ...").
    """

    name = "TP-Link"
    manufacturers = ("tplink",)
    _SLUG = re.compile(r"^[a-z0-9][a-z0-9\-]{1,40}$")
    _TITLE = re.compile(
        r"(?P<model>[A-Za-z0-9][A-Za-z0-9 \-+]{1,40}?)\((?P<region>[A-Z]{2,4})\)"
        r"_V(?P<hw>\d+)(?:\.\d+)?_(?P<version>\d+(?:\.\d+)+(?:\s*Build\s*\d{8})?)"
    )

    def lookup_key(self, ci: ConfigurationItem) -> str | None:
        """ "tl-sg108e|6" for model TL-SG108E, hardware 6.0."""
        if not (ci.model and ci.firmware and version_key(ci.firmware)):
            return None
        slug = re.sub(r"\s+", "-", ci.model.split("(")[0].strip().lower())
        major = hardware_major(ci.hardware_version)
        if not self._SLUG.match(slug) or major is None:
            return None
        return f"{slug}|{major}"

    def page_url(self, key: str) -> str:
        """Global English page of this model and hardware version."""
        slug, major = key.split("|")
        return f"https://www.tp-link.com/en/support/download/{slug}/v{major}/"

    def parse(self, key: str, page: str) -> list[FirmwareRelease]:
        """Titles of the right model and hardware version."""
        slug, major = key.split("|")
        text = html.unescape(re.sub(r"<[^>]+>", " ", page))
        found: dict[str, FirmwareRelease] = {}
        for match in self._TITLE.finditer(text):
            if _norm(match["model"]) != _norm(slug) or match["hw"] != major:
                continue
            version = re.sub(r"\s+", " ", match["version"]).strip()
            found.setdefault(version, FirmwareRelease(version, match.group(0)))
        return list(found.values())


SOURCES: tuple[VendorFirmwareSource, ...] = (TplinkFirmwareSource(),)


def source_for(ci: ConfigurationItem) -> tuple[VendorFirmwareSource, str] | None:
    """The source and page key for a CI, if any source can look it up."""
    if not ci.firmware or ci.ci_class in ("service", "application"):
        return None
    for source in SOURCES:
        if source.handles(ci) and (key := source.lookup_key(ci)):
            return source, key
    return None


def cache_key(source: VendorFirmwareSource, key: str) -> str:
    """Key in the stored results."""
    return f"{_norm(source.name)}:{key}"


def pending_update(
    ci: ConfigurationItem,
    source: VendorFirmwareSource,
    key: str,
    result: dict[str, Any],
) -> dict[str, Any] | None:
    """A pending update for the CI if the stored newest release is newer."""
    latest = result.get("latest")
    if not latest or not is_newer(latest, ci.firmware):
        return None
    return {
        "source": "vendor_firmware",
        "title": f"{source.name} {ci.model} firmware",
        "installed": ci.firmware,
        "latest": latest,
        "link": source.page_url(key),
    }
