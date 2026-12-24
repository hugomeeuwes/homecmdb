"""Helpers shared by the NAS adapters (Synology, ...): health and sizes."""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

#: Parts of a volume or pool status that mean "act now". Anything else
#: (normal, online, scrubbing, expanding, ...) is not reported: an unknown
#: word must not become a false alarm.
_BAD_POOL = re.compile(
    r"degrad|crash|fail|fault|critical|offline|unavail|removed|suspend|missing"
    r"|broken|read.?only|error|corrupt",
    re.IGNORECASE,
)
#: Drive health words that mean "fine" or "no data", in any of the systems.
_DISK_GOOD = frozenset({"normal", "good", "ok", "passed", "healthy", "safe"})
_DISK_UNKNOWN = frozenset(
    {
        "",
        "unknown",
        "none",
        "null",
        "n/a",
        "not_supported",
        "not_support",
        "unsupported",
    }
)
#: Disks of a virtual machine (no SMART of their own).
_VIRTUAL_DISK = ("qemu", "virtio", "vmware", "vbox", "virtual disk", "xen")

#: What makes the NAS itself ask the vendor's servers is read this often.
SLOW_INTERVAL = 12 * 3600


def to_int(value: Any) -> int | None:
    """An integer from a number or numeric text, else None."""
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def text(value: Any) -> str | None:
    """Trimmed text, None when empty."""
    return str(value).strip() or None if value is not None else None


def percent_used(total: int | None, used: int | None) -> int | None:
    """How full, in whole percent; None when the size is not known."""
    if not total or used is None or total < 0 or used < 0:
        return None
    return min(round(used * 100 / total), 100)


def pool_health(status: Any) -> str | None:
    """The status of a volume or pool when it needs attention, else None."""
    value = text(status)
    return value.lower() if value and _BAD_POOL.search(value) else None


def disk_health(status: Any) -> str | None:
    """GOOD, None (no data) or the system's own word in capitals."""
    value = (text(status) or "").lower()
    if value in _DISK_UNKNOWN:
        return None
    return "GOOD" if value in _DISK_GOOD else value.upper()


def is_virtual_disk(*texts: Any) -> bool:
    """Whether a disk's vendor or model is that of a hypervisor."""
    joined = " ".join(str(t or "") for t in texts).lower()
    return any(word in joined for word in _VIRTUAL_DISK)


def version_key(version: str) -> tuple[tuple[int, ...], ...]:
    """Orders versions such as 1.10-0002 > 1.9-0003."""
    return tuple(
        tuple(int(n) for n in re.findall(r"\d+", part)) for part in version.split("-")
    )


class SlowCache:
    """Remembers answers that should not be asked for at every poll."""

    def __init__(self, interval: float = SLOW_INTERVAL) -> None:
        """``interval``: seconds an answer stays valid."""
        self._interval = interval
        self._values: dict[str, tuple[float, Any]] = {}

    async def get(self, key: str, read: Callable[[], Awaitable[Any]]) -> Any:
        """The remembered answer, or a new one when it is too old.

        A failed read (None) is remembered as well, so a NAS without internet
        access is not asked again at every poll.
        """
        now = time.monotonic()
        if key in self._values and now - self._values[key][0] < self._interval:
            return self._values[key][1]
        value = await read()
        self._values[key] = (now, value)
        return value
