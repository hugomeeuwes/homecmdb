"""Home batteries: recognised by what they measure, not by brand.

A home battery (or power station) reports a state of charge *and* something
a phone or a door sensor does not: energy charged and discharged, a storage
capacity in kWh, or battery power next to solar power. That holds for nearly every integration, so a new
brand needs no code. Only when an integration gives nothing but a state of
charge do the name prefixes in ``BATTERY_INTEGRATION_PREFIXES`` help.

Cars, phones, UPSes, robots and the like also have batteries; ``excluded``
keeps them out. Everything here is read from entities that exist already.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

#: Integrations (start of the domain) that are about home batteries.
BATTERY_INTEGRATION_PREFIXES = (
    "alphaess",
    "anker_solix",
    "e3dc",
    "foxess",
    "homevolt",
    "indevolt",
    "marstek",
    "omnibattery",
    "powerwall",
    "senec",
    "sessy",
    "sigen",
    "sonnen",
    "zendure",
    "zinvolt",
)
#: Devices with one of these are a car, phone, robot, camera, ...
_OTHER_DEVICE_DOMAINS = frozenset(
    {
        "camera",
        "climate",
        "device_tracker",
        "lawn_mower",
        "lock",
        "media_player",
        "vacuum",
    }
)
_OTHER_INTEGRATIONS = frozenset({"mobile_app", "nut", "apcupsd"})
#: Less than this (kWh) is a tool, bike or robot battery.
MIN_CAPACITY = 0.5

_KWH = {"wh": 0.001, "kwh": 1.0, "mwh": 1000.0}
_UNKNOWN = ("", "unknown", "unavailable", "none")
_SPLIT = re.compile(r"[^a-z0-9]+")


def _re(words: str) -> re.Pattern[str]:
    """Whole words in a key such as "battery_state_of_charge"."""
    return re.compile(rf"(?:^|_)(?:{words})(?=_|$)")


_VEHICLE = _re(r"odometer|mileage|range|tire|tyre|tpms|vehicle")
_UPS = _re(r"ups")
# A setting or limit, not the level itself.
_LIMIT = _re(
    r"reserve|reserved|backup|min|minimum|max|maximum|limit|target|cutoff|cut_off"
    r"|threshold|low|warning|restart|configured|stop|until|start|recovery|load"
)
_SOC = _re(
    r"soc|state_of_charge|charge_level|battery_level|battery_percentage"
    r"|percentage_charged|storage_level|statement_of_charge"
)
_SOH = _re(r"soh|state_of_health|battery_health|health")
_CYCLES = _re(r"cycles?|cycle_count|full_cycles")
_CHARGED = _re(r"charged?|charging|battery_import(?:ed)?|battery_in")
_DISCHARGED = _re(r"discharged?|discharging|battery_export(?:ed)?|battery_out")
_IMPORTED = _re(r"import(?:ed)?")
_EXPORTED = _re(r"export(?:ed)?")
_POWER = _re(r"battery_power")
_CAPACITY = _re(r"capacity|total_pack_energy|battery_total_energy|rated_energy")
_STORED = _re(r"remaining|available|left|stored")
_RATED = _re(r"rated|nominal|designed?|installed")
_PART = _re(r"pack_?\d*|module_?\d*|cell|phase|l[123]|[a-d]|\d+")
# Shown by an inverter, not by a battery on its own.
_PV = _re(r"pv\d*|ppv\d*|solar|mppt\d*|photovoltaics?|string_?\d*|panels?|inverter")

_MODEL = _re(r"battery_model")
_MAKER = _re(r"battery_(?:manufacturer|brand)")
_SERIAL = _re(r"serial_number|serial|sn|sn_code")
_FIRMWARE = _re(r"(?:firmware|software|fw|sw)(?:_version)?")


@dataclass(slots=True)
class BatteryEntity:
    """One entity of a device, as far as it matters here."""

    domain: str
    key: str  # see ``make_key``
    device_class: str | None = None
    unit: str | None = None
    state: str | None = None

    @property
    def number(self) -> float | None:
        """The state as a finite number."""
        try:
            value = float(self.state or "")
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    @property
    def text(self) -> str | None:
        """The state as text, None when there is none."""
        value = (self.state or "").strip()
        return None if value.lower() in _UNKNOWN else value

    @property
    def kwh(self) -> float | None:
        """The state in kWh, for an energy unit."""
        factor = _KWH.get((self.unit or "").lower())
        if factor is None or (value := self.number) is None:
            return None
        return value * factor


def make_key(
    translation_key: str | None, name: str | None, unique_id: str | None
) -> str:
    """Words that say what an entity is: "battery_soc".

    The unique id only counts when there is nothing else: it often contains
    the name or serial number of the device.
    """
    text = translation_key or name or unique_id or ""
    return _SPLIT.sub("_", text.lower()).strip("_")


@dataclass(slots=True)
class BatteryFacts:
    """What a device tells about the storage in or behind it."""

    level: bool = False  # it has a state-of-charge sensor at all
    flows: bool = False  # energy in and energy out
    storage: bool = False  # a capacity or stored energy
    solar: bool = False  # it also reports solar panels: a hybrid inverter
    soc: float | None = None
    capacity: float | None = None  # kWh
    health: float | None = None
    cycles: int | None = None
    moved: float | None = None  # kWh charged + discharged
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    firmware: str | None = None

    @property
    def in_use(self) -> bool:
        """There really is a battery: many inverters without one report 0 %."""
        if self.moved is not None:
            return self.moved > 0
        return bool(self.soc)

    def as_info(self) -> dict[str, str]:
        """Values for ``ConfigurationItem.energy``."""
        values = {
            "battery_soc": self.soc,
            "battery_capacity": self.capacity,
            "battery_health": self.health,
            "battery_cycles": self.cycles,
        }
        return {k: f"{round(v, 2):g}" for k, v in values.items() if v is not None}


def is_level(entity: BatteryEntity) -> bool:
    """A state of charge, not a limit, reserve or health percentage."""
    return (
        entity.domain == "sensor"
        and (entity.unit in (None, "%"))
        and (
            entity.device_class == "battery"
            or (entity.unit == "%" and bool(_SOC.search(entity.key)))
        )
        and not _LIMIT.search(entity.key)
        and not _SOH.search(entity.key)
    )


def excluded(integrations: Iterable[str], entities: Iterable[BatteryEntity]) -> bool:
    """A car, phone, UPS, robot, ...: its battery is not a home battery."""
    if _OTHER_INTEGRATIONS.intersection(integrations):
        return True
    return any(
        e.domain in _OTHER_DEVICE_DOMAINS
        or e.device_class in ("distance", "speed")
        or _VEHICLE.search(e.key)
        or _UPS.search(e.key)
        for e in entities
    )


def _first(
    entities: list[BatteryEntity],
    value: Callable[[BatteryEntity], float | str | None],
) -> float | str | None:
    """First known value; whole-battery entities before those of one part."""
    for entity in sorted(entities, key=lambda e: bool(_PART.search(e.key))):
        if (found := value(entity)) is not None:
            return found
    return None


def read_battery(
    integrations: Iterable[str],
    entities: list[BatteryEntity],
    *,
    sure: bool = False,
) -> BatteryFacts | None:
    """Facts of the home battery in this device, or None if it has none.

    ``sure``: its name or model says already that it is a home battery.
    """
    integrations = list(integrations)
    sensors = [e for e in entities if e.domain == "sensor"]
    levels = [e for e in sensors if is_level(e)]
    stored = [
        e
        for e in sensors
        if e.device_class == "energy_storage"
        or ((e.unit or "").lower() in _KWH and _CAPACITY.search(e.key))
    ]
    if not levels and not stored:
        return None
    if not sure and excluded(integrations, entities):
        return None
    energy = [
        e
        for e in sensors
        if e.device_class == "energy" or (e.unit or "").lower() in _KWH
    ]
    energy = [e for e in energy if e not in stored]
    out = [e for e in energy if _DISCHARGED.search(e.key)]
    into = [e for e in energy if _CHARGED.search(e.key) and e not in out]
    solar = any(_PV.search(e.key) for e in sensors)
    if levels and not (into or out) and not solar:
        # A plug-in battery counts what it takes from and gives to the socket.
        into = [e for e in energy if _IMPORTED.search(e.key)]
        out = [e for e in energy if _EXPORTED.search(e.key)]

    capacities = [
        e
        for e in stored
        if _CAPACITY.search(e.key)
        and not _STORED.search(e.key)
        and not _re("reserve").search(e.key)
        and e.kwh
    ]
    rated = [e for e in capacities if _RATED.search(e.key)]
    capacity = _first(rated or capacities, lambda e: e.kwh)
    facts = BatteryFacts(
        level=bool(levels),
        flows=bool(into and out),
        storage=bool(stored),
        solar=solar,
        capacity=capacity,
    )
    if not sure and capacity is not None and capacity < MIN_CAPACITY:
        return None
    known = sure or any(
        i.startswith(BATTERY_INTEGRATION_PREFIXES) for i in integrations
    )
    # A laptop knows the power of its battery too, but has no solar panels.
    power = solar and any(
        e.device_class == "power" and _POWER.search(e.key) for e in sensors
    )
    if not (
        (levels and (facts.flows or facts.storage or known or power))
        or (facts.storage and (facts.flows or known))
    ):
        return None

    facts.soc = _first(levels, lambda e: _percent(e.number))
    facts.health = _first(
        [e for e in sensors if e.unit == "%" and _SOH.search(e.key)],
        lambda e: _percent(e.number) or None,
    )
    cycles = _first(
        [
            e
            for e in sensors
            if _CYCLES.search(e.key)
            and e.device_class is None
            and (e.unit or "").lower() in ("", "cycles", "cycle", "x")
        ],
        lambda e: e.number,
    )
    facts.cycles = int(cycles) if cycles is not None else None
    moved = [v for e in (*into, *out) if (v := e.kwh) is not None]
    facts.moved = sum(moved) if moved else None

    texts = [e for e in sensors if not _PART.search(e.key)]
    for attr, pattern in (
        ("manufacturer", _MAKER),
        ("model", _MODEL),
        ("serial_number", _SERIAL),
        ("firmware", _FIRMWARE),
    ):
        found = [e for e in texts if pattern.search(e.key) and e.unit is None]
        # An inverter's own serial number is not that of its battery.
        if facts.solar:
            found = [e for e in found if "battery" in e.key or "bms" in e.key]
        setattr(facts, attr, _first(found, lambda e: e.text))
    return facts


def _percent(value: float | None) -> float | None:
    return value if value is not None and 0 <= value <= 100 else None
