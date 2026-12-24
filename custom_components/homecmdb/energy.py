"""Energy equipment: smart meters, P1 readers, solar, batteries, chargers.

Everything is derived from what Home Assistant already knows, without any
setup: the integration, device names and models, and generic entity data
(translation keys, device classes). No integration is required; the lists
below only make the guesses better.

What it adds to the CMDB:

* an energy role per CI (electricity meter, gas meter, P1 reader, solar
  inverter, micro inverter, solar gateway, battery, EV charger, ...);
* the smart meter's own hardware (make, model, equipment id, DSMR version)
  from what a P1 reader reports, as a CI of its own when Home Assistant has
  no device for the meter itself;
* relations: the P1 reader *reads* the meter, a gas/water/heat meter talks
  to the electricity meter over M-Bus (``connected_to``);
* home batteries (see home_battery.py): on their own, in an inverter (then
  a CI of their own, derived from the inverter) or behind a gateway;
* UPSes (see ups.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .home_battery import BatteryFacts
from .ups import UpsFacts

ROLE_ELECTRICITY_METER = "electricity_meter"
ROLE_GAS_METER = "gas_meter"
ROLE_WATER_METER = "water_meter"
ROLE_HEAT_METER = "heat_meter"
ROLE_P1_READER = "p1_reader"
ROLE_METER_READER = "meter_reader"  # reads the meter's LED, IR port or pulses
ROLE_ENERGY_MONITOR = "energy_monitor"  # sub-meter, energy socket, clamp
ROLE_SOLAR_INVERTER = "solar_inverter"
ROLE_MICRO_INVERTER = "micro_inverter"
ROLE_SOLAR_GATEWAY = "solar_gateway"  # Envoy, DTU, ECU: collects inverters
ROLE_BATTERY = "battery"  # home battery (not a device's battery level)
ROLE_BATTERY_GATEWAY = "battery_gateway"  # controls batteries of their own
ROLE_EV_CHARGER = "ev_charger"
ROLE_UPS = "ups"

ENERGY_ROLES = (
    ROLE_ELECTRICITY_METER,
    ROLE_GAS_METER,
    ROLE_WATER_METER,
    ROLE_HEAT_METER,
    ROLE_P1_READER,
    ROLE_METER_READER,
    ROLE_ENERGY_MONITOR,
    ROLE_SOLAR_INVERTER,
    ROLE_MICRO_INVERTER,
    ROLE_SOLAR_GATEWAY,
    ROLE_BATTERY,
    ROLE_BATTERY_GATEWAY,
    ROLE_EV_CHARGER,
    ROLE_UPS,
)
#: A battery level on these is stored energy: low is normal, not a battery
#: to replace, and the device does not sleep to save it.
STORAGE_ROLES = frozenset(
    {
        ROLE_BATTERY,
        ROLE_BATTERY_GATEWAY,
        ROLE_SOLAR_INVERTER,
        ROLE_MICRO_INVERTER,
        ROLE_SOLAR_GATEWAY,
    }
)
#: Meters that hang on the electricity meter's M-Bus (DSMR).
MBUS_METER_ROLES = frozenset({ROLE_GAS_METER, ROLE_WATER_METER, ROLE_HEAT_METER})
#: Devices that read the meter, and may tell which meter it is.
READER_ROLES = frozenset({ROLE_P1_READER, ROLE_METER_READER})
METER_ROLES = MBUS_METER_ROLES | {ROLE_ELECTRICITY_METER}

#: Integrations for solar inverters (their devices are inverters unless the
#: name says gateway).
SOLAR_INTEGRATIONS = frozenset(
    {
        "apsystems",
        "aurora_abb_powerone",
        "autarco",
        "envertech_evt800",
        "enphase_envoy",
        "foxess",
        "foxess_modbus",
        "fronius",
        "goodwe",
        "growatt_server",
        "huawei_solar",
        "hoymiles",
        "imeon_inverter",
        "kaco_modbus",
        "kaco_rs485",
        "kostal_plenticore",
        "omnik_inverter",
        "opendtu",
        "saj",
        "sma",
        "solaredge",
        "solaredge_local",
        "solaredge_modbus",
        "solarlog",
        "solarman",
        "solax",
        "sofar",
        "solis",
        "solis_modbus",
        "solax_modbus",
        "sungrow",
        "sunsynk",
        "zeversolar",
        "fronius_solarweb",
    }
)
BATTERY_INTEGRATIONS = frozenset({"powerwall", "sonnen", "sonnenbatterie"})
#: Words that make "charger" something else than a car charger
#: ("inverter/charger", "solar charger", "battery charger").
_NOT_EV_WORDS = frozenset(
    {"inverter", "omvormer", "solar", "mppt", "battery", "batterij", "multiplus"}
)
EV_CHARGER_INTEGRATIONS = frozenset(
    {
        "alfen_wallbox",
        "blue_current",
        "easee",
        "exicom_spin_ble",
        "go_echarger",
        "goecharger",
        "greencell",
        "keba",
        "lektrico",
        "nexblue",
        "ohme",
        "openevse",
        "peblar",
        "silla_prism",
        "technove",
        "tesla_wall_connector",
        "v2c",
        "wallbox",
        "zaptec",
        "nrgkick",
    }
)
#: Readers on the meter's infrared port, LED or pulse output.
OPTICAL_READER_INTEGRATIONS = frozenset(
    {"edl21", "energieleser", "iometer", "powerfox_local", "wattwaechter", "youless"}
)
#: Readers on the P1 port.
P1_READER_INTEGRATIONS = frozenset({"earn_e_p1", "pure_energie"})
#: Meters and clamps of the house itself, next to the utility's meter.
MONITOR_INTEGRATIONS = frozenset(
    {"emonitor", "iammeter", "iotawatt", "iskra", "sense", "smappee"}
)
#: Integrations that read a smart meter (their meter devices are the meter's).
METER_READER_INTEGRATIONS = frozenset(
    {"dsmr", "dsmr_reader", "homewizard", "p1_monitor", "slimmelezer"}
)

#: Entities a P1 reader has that describe the meter it reads.
METER_MODEL_KEYS = frozenset({"meter_model"})
METER_ID_KEYS = frozenset(
    {"unique_meter_id", "equipment_identifier", "meter_number", "electricity_id"}
)
METER_VERSION_KEYS = frozenset({"dsmr_version", "smr_version"})
METER_INFO_KEYS = METER_MODEL_KEYS | METER_ID_KEYS | METER_VERSION_KEYS
#: Entities without a translation key (ESPHome DSMR / SlimmeLezer): the end
#: of their name or unique id says what they are.
METER_KEY_ALIASES = {
    "identification": "meter_model",  # telegram header "/ISK5\\2M550T-1012"
    "p1_version": "dsmr_version",
    "p1_version_be": "dsmr_version",
    "equipment_id": "unique_meter_id",
    "electricity_equipment_id": "unique_meter_id",
}
_NON_WORD = re.compile(r"[^a-z0-9]+")


def entity_key(
    translation_key: str | None, name: str | None, unique_id: str | None
) -> str | None:
    """The translation key, or the meter key an entity name/unique id implies."""
    if translation_key:
        return translation_key
    for text in (name, unique_id):
        norm = _NON_WORD.sub("_", (text or "").lower()).strip("_")
        if not norm:
            continue
        # Longest alias first: "p1_version_be" before "p1_version".
        for alias in sorted(METER_KEY_ALIASES, key=len, reverse=True):
            if norm == alias or norm.endswith(f"_{alias}"):
                if alias == "equipment_id" and norm.endswith(
                    ("gas_equipment_id", "water_equipment_id", "sub_equipment_id")
                ):
                    break
                return METER_KEY_ALIASES[alias]
    return None


#: Entities only an electricity meter (as a device of its own) has.
_ELECTRICITY_KEY = re.compile(
    r"^(electricity_(used|delivered)_tariff_\d|electricity_(imported|exported)_total"
    r"|current_electricity_(usage|delivery)|electricity_active_tariff)$"
)
_GAS_KEY = re.compile(r"^(hourly_)?gas_meter_reading$")
_WATER_KEY = re.compile(r"^water_meter_reading$")
_HEAT_KEY = re.compile(r"^heat_meter_reading$")

_WORDS = re.compile(r"[a-z0-9]+")
_MICRO_MODEL = re.compile(
    r"^(iq\s?\d|m\d{3}\b|s\d{3}\b|hms?-|hmt-|ds3|qs1|qt2|ez1|yc\d{3,4}|tsun|deye\s?sun-m)",
    re.IGNORECASE,
)

#: FLAG manufacturer codes at the start of a DSMR telegram header
#: ("/ISK5\\2M550T-1012"). Only well-documented codes.
FLAG_MANUFACTURERS = {
    "ISK": "Iskra",
    "KFM": "Kaifa",
    "KMP": "Kamstrup",
    "KAM": "Kamstrup",
    "Ene": "Sagemcom",
    "SAG": "Sagemcom",
    "LGB": "Landis+Gyr",
    "LGZ": "Landis+Gyr",
    "ELS": "Elster",
    "EMH": "EMH",
    "XMX": "Xemex",
    "FLU": "Fluvius",
    "SIE": "Siemens",
}
#: Brand words in a meter model text ("ISKRA 2M550T-1012", "Kaifa MA105").
_BRANDS = {
    "iskra": "Iskra",
    "iskraemeco": "Iskra",
    "kaifa": "Kaifa",
    "kamstrup": "Kamstrup",
    "sagemcom": "Sagemcom",
    "landis": "Landis+Gyr",
    "landis+gyr": "Landis+Gyr",
    "elster": "Elster",
    "honeywell": "Honeywell",
    "itron": "Itron",
    "xemex": "Xemex",
    "siemens": "Siemens",
    "flonidan": "Flonidan",
    "pipersberg": "Pipersberg",
    "sensus": "Sensus",
    "diehl": "Diehl",
    "zenner": "Zenner",
    "kromschroder": "Kromschröder",
}


@dataclass(slots=True)
class EnergyFacts:
    """Meter data a reader reports (from its entity states)."""

    manufacturer: str | None = None
    model: str | None = None
    equipment_id: str | None = None
    protocol: str | None = None  # "DSMR 5.0"
    raw_model: str | None = None

    def as_info(self) -> dict[str, str]:
        info = {}
        if self.protocol:
            info["protocol"] = self.protocol
        if self.equipment_id:
            info["equipment_id"] = self.equipment_id
        if self.raw_model and self.raw_model != " ".join(
            filter(None, (self.manufacturer, self.model))
        ):
            info["meter_model"] = self.raw_model
        return info


@dataclass(slots=True)
class DeviceHints:
    """What is known about one CI for the energy guess."""

    integrations: list[str]
    name: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    service: bool = False
    has_mac: bool = False
    translation_keys: set[str] = field(default_factory=set)
    # (device_class, state_class) of the sensors
    sensor_classes: set[tuple[str | None, str | None]] = field(default_factory=set)
    entity_domains: set[str] = field(default_factory=set)
    battery: BatteryFacts | None = None  # see home_battery.read_battery
    ups: UpsFacts | None = None  # see ups.read_ups


def _words(*texts: str | None) -> list[str]:
    return _WORDS.findall(" ".join(t for t in texts if t).lower())


def _has_phrase(words: list[str], *phrases: str) -> bool:
    text = " " + " ".join(words) + " "
    return any(f" {p} " in text for p in phrases)


_INVERTER_WORDS = ("inverter", "omvormer", "wechselrichter")


def _is_solar_gateway(words: list[str], solar: bool) -> bool:
    if _has_phrase(words, "envoy", "opendtu", "ahoydtu", "iq gateway"):
        return True
    return solar and _has_phrase(words, "dtu", "ecu")


def detect_role(hints: DeviceHints) -> str | None:
    """The energy role of a device, or None. Generic: names, entities."""
    if set(hints.integrations) == {"marketplace"}:
        return None  # the installed integration "Foo Wallbox", not a wallbox
    words = _words(hints.name, hints.model)
    model_words = _words(hints.model)
    keys = hints.translation_keys
    integrations = set(hints.integrations)
    device_classes = {dc for dc, _ in hints.sensor_classes}
    solar = bool(integrations & SOLAR_INTEGRATIONS)

    # Chargers and batteries first: their names are clear and they often
    # come with solar integrations.
    if hints.ups is not None and not hints.service:
        return ROLE_UPS
    # Some charger brands also sell the meter that goes with it.
    if integrations & EV_CHARGER_INTEGRATIONS and {"meter", "em", "3em"} & set(words):
        return ROLE_ENERGY_MONITOR
    if (
        integrations & EV_CHARGER_INTEGRATIONS
        or _has_phrase(
            words,
            "wallbox",
            "laadpaal",
            "laadpunt",
            "evse",
            "wall connector",
            "charge point",
            "charging station",
            "zappi",
        )
        or ("charger" in words and not _NOT_EV_WORDS & set(words))
    ) and "device_tracker" not in hints.entity_domains:
        return ROLE_EV_CHARGER
    if _has_phrase(
        words,
        "home battery",
        "thuisbatterij",
        "plug in battery",
        "powerwall",
        "encharge",
        "iq battery",
        "battery storage",
        "energy storage",
        "thuisaccu",
    ) or (integrations & BATTERY_INTEGRATIONS and not hints.service):
        return ROLE_BATTERY
    # A gateway or inverter that also reports the storage behind it keeps its
    # own role; the battery gets a CI of its own (see inventory.py).
    if _is_solar_gateway(words, solar):
        return ROLE_SOLAR_GATEWAY
    if hints.battery is not None and not hints.service:
        inverter = _has_phrase(words, *_INVERTER_WORDS)
        if inverter or (solar and hints.battery.solar):
            return ROLE_SOLAR_INVERTER
        return ROLE_BATTERY

    # Smart meter and P1 readers.
    # A device that reports the meter's model/id reads a meter. A network
    # device doing so is a P1 reader (dongle); a service (DSMR Reader, P1
    # Monitor) or the meter device itself is not.
    if (
        keys & METER_INFO_KEYS
        and not integrations & OPTICAL_READER_INTEGRATIONS
        and (hints.has_mac or _has_phrase(words, "p1", "p1 meter", "slimmelezer"))
    ):
        return ROLE_P1_READER
    if not hints.service:
        if integrations & P1_READER_INTEGRATIONS:
            return ROLE_P1_READER
        if integrations & OPTICAL_READER_INTEGRATIONS:
            return ROLE_METER_READER
        if integrations & MONITOR_INTEGRATIONS:
            return ROLE_ENERGY_MONITOR
    if any(_ELECTRICITY_KEY.match(k) for k in keys) and not hints.has_mac:
        return ROLE_ELECTRICITY_METER
    if any(_GAS_KEY.match(k) for k in keys) and not hints.has_mac:
        return ROLE_GAS_METER
    if any(_WATER_KEY.match(k) for k in keys) and not hints.has_mac:
        return ROLE_WATER_METER
    if any(_HEAT_KEY.match(k) for k in keys) and not hints.has_mac:
        return ROLE_HEAT_METER
    # The name first: a meter behind a reader may carry the reader's model.
    for texts in (_words(hints.name), words):
        if _has_phrase(texts, "gas meter", "gasmeter"):
            return ROLE_GAS_METER
        if _has_phrase(texts, "water meter", "watermeter", "warm water meter"):
            return ROLE_WATER_METER
        if _has_phrase(texts, "heat meter", "warmtemeter", "inlet heat meter"):
            return ROLE_HEAT_METER
        if _has_phrase(texts, "p1 meter", "p1 dongle", "p1 reader", "slimmelezer"):
            return ROLE_P1_READER
        if _has_phrase(texts, "electricity meter", "slimme meter", "smart meter"):
            return ROLE_ELECTRICITY_METER
    if (
        device_classes - {None, "timestamp", "signal_strength", "enum"} == {"gas"}
        and ("gas", "total_increasing") in hints.sensor_classes
        and not hints.has_mac
        and hints.entity_domains <= {"sensor"}
    ):
        return ROLE_GAS_METER
    if _has_phrase(words, "kwh meter", "energy socket", "energy meter", "energiemeter"):
        return ROLE_ENERGY_MONITOR

    # Solar.
    if _MICRO_MODEL.match(hints.model or "") and (solar or "inverter" in words):
        return ROLE_MICRO_INVERTER
    if _has_phrase(words, "micro inverter", "microinverter", "micro omvormer"):
        return ROLE_MICRO_INVERTER
    if _has_phrase(words, *_INVERTER_WORDS) and (
        solar or not hints.entity_domains & {"climate", "water_heater", "fan"}
    ):
        return ROLE_SOLAR_INVERTER
    # A backup switch or meter of a solar brand is no inverter.
    if solar and {"enpower", "collar", "meter", "controller"} & set(model_words):
        return None
    if solar and not hints.service and model_words:
        return ROLE_SOLAR_INVERTER
    return None


def decode_equipment_id(value: str | None) -> str | None:
    """A DSMR equipment id; hex-encoded ASCII ("4530...") is decoded."""
    if not value:
        return None
    text = str(value).strip()
    if text.lower() in ("unknown", "unavailable", "none", ""):
        return None
    if len(text) >= 8 and len(text) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", text):
        try:
            decoded = bytes.fromhex(text).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            return text
        if decoded.isprintable() and decoded.strip():
            return decoded.strip()
    return text


def format_protocol(value: str | None) -> str | None:
    """DSMR version as reported ("50", "5.0", "42", "5B") → "DSMR 5.0"."""
    if not value:
        return None
    text = str(value).strip()
    if text.lower() in ("unknown", "unavailable", "none", ""):
        return None
    if text.upper().startswith(("DSMR", "SMR", "ESMR")):
        return text
    if re.fullmatch(r"\d{2}", text):
        text = f"{text[0]}.{text[1]}"
    return f"DSMR {text}"


def parse_meter_model(value: str | None) -> tuple[str | None, str | None]:
    """Make and model from a meter model text or telegram header.

    "ISKRA 2M550T-1012" → (Iskra, 2M550T-1012); "/ISK5\\2M550T-1012" →
    (Iskra, 2M550T-1012). Unknown brands keep the whole text as model.
    """
    if not value:
        return None, None
    text = str(value).strip()
    if text.lower() in ("unknown", "unavailable", "none", ""):
        return None, None
    if text.startswith("/") and len(text) > 5:
        flag, rest = text[1:4], text[5:]
        rest = rest.lstrip("\\").strip()
        maker = FLAG_MANUFACTURERS.get(flag) or FLAG_MANUFACTURERS.get(flag.upper())
        return maker, rest or None
    first, _, rest = text.partition(" ")
    maker = _BRANDS.get(first.lower().rstrip(":,"))
    if maker:
        return maker, rest.strip() or None
    return None, text


def meter_facts(states: dict[str, str | None]) -> EnergyFacts:
    """Meter facts from a reader's entity states, by translation key."""
    facts = EnergyFacts()
    for key, state in states.items():
        if key in METER_MODEL_KEYS and state:
            facts.raw_model = state.strip()
            facts.manufacturer, facts.model = parse_meter_model(state)
        elif key in METER_ID_KEYS:
            facts.equipment_id = decode_equipment_id(state) or facts.equipment_id
        elif key in METER_VERSION_KEYS:
            facts.protocol = format_protocol(state) or facts.protocol
    return facts
