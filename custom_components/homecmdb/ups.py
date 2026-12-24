"""UPSes (uninterruptible power supplies), from what Home Assistant knows.

Network UPS Tools (``nut``) and APC UPS Daemon (``apcupsd``) cover nearly
every brand: APC, Eaton, CyberPower, Riello, ... Any other integration
counts when a device shows both a battery level and the time it can run on
that battery with its load, which nothing but a UPS does.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .home_battery import BatteryEntity

UPS_INTEGRATIONS = frozenset({"nut", "apcupsd"})

_RUNTIME = re.compile(
    r"^(ups_)?(battery_)?(runtime(_remaining|_left)?|time_left|remaining_runtime)$"
)
_LOAD = re.compile(r"^(ups_|output_)?load(_capacity|_percent(age)?)?$")
_RATING = re.compile(r"^(ups_)?(realpower_nominal|nominal_output_power|nominal_power)$")
_STATUS = re.compile(r"^(ups_)?status(_display)?$")
# "battery.date" of NUT is when the battery was fitted, or made.
_BATTERY_DATE = re.compile(r"^battery_(replacement_|replace_|mfr_)?date$")
_MINUTES = {"s": 1 / 60, "min": 1.0, "h": 60.0}


@dataclass(slots=True)
class UpsFacts:
    """What a UPS tells about itself."""

    runtime: float | None = None  # minutes
    load: float | None = None  # percent
    rating: float | None = None  # W
    status: str | None = None
    battery_date: str | None = None

    def as_info(self) -> dict[str, str]:
        """Values for ``ConfigurationItem.energy``."""
        values = {
            "ups_status": self.status,
            "ups_runtime": _number(self.runtime),
            "ups_load": _number(self.load),
            "ups_rating": _number(self.rating),
            "ups_battery_date": self.battery_date,
        }
        return {k: v for k, v in values.items() if v}


def _number(value: float | None) -> str | None:
    return None if value is None else f"{round(value, 1):g}"


def read_ups(
    integrations: Iterable[str], entities: Iterable[BatteryEntity]
) -> UpsFacts | None:
    """Facts of a UPS, or None when the device is not one.

    A power strip read through NUT (a PDU) has no battery, so is no UPS.
    """
    sensors = [e for e in entities if e.domain == "sensor"]
    level = any(e.device_class == "battery" for e in sensors)
    runtime = [e for e in sensors if _RUNTIME.match(e.key)]
    load = [e for e in sensors if _LOAD.match(e.key) and e.unit == "%"]
    if UPS_INTEGRATIONS.intersection(integrations):
        if not (level or runtime):
            return None
    elif not (level and runtime and load):
        return None

    def first(pattern: re.Pattern[str]) -> str | None:
        found = [e for e in sensors if pattern.match(e.key) and e.text]
        # "Online" before the raw "OL".
        found.sort(key=lambda e: not e.key.endswith("_display"))
        return found[0].text if found else None

    minutes = [
        value * _MINUTES[e.unit or ""]
        for e in runtime
        if e.unit in _MINUTES and (value := e.number) is not None
    ]
    return UpsFacts(
        runtime=minutes[0] if minutes else None,
        load=next((e.number for e in load if e.number is not None), None),
        rating=next(
            (
                e.number
                for e in sensors
                if _RATING.match(e.key) and e.unit == "W" and e.number
            ),
            None,
        ),
        status=first(_STATUS),
        battery_date=first(_BATTERY_DATE),
    )
