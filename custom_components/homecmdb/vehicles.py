"""Which Home Assistant devices are vehicles: cars, motorcycles, e-bikes.

Generic, for any brand. Integrations tell it themselves with a category in
their manifest ("Cars & EVs", "Bikes & scooters"); well-known custom ones
without a category are listed below. Any other device is a vehicle when it
is identified by a vehicle identification number (VIN) and has a location.

The brand proves nothing: chargers, home batteries and solar systems often
come from the same integration as the car. They are left alone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

CATEGORIES = frozenset(
    {"vehicles_transport.cars_evs", "vehicles_transport.bikes_scooters"}
)
_ENERGY_CATEGORY = "energy"
# In a vehicle category, but not about the user's own vehicle: rental
# stations, a route planner, and a garage door button in the car.
_NOT_A_VEHICLE = frozenset({"abrp", "citybikes", "gentex_homelink"})

#: Custom integrations of which every device is a vehicle.
_CUSTOM = frozenset(
    {
        "audiconnect",
        "bmw_connected_drive",
        "bosch_ebike",
        "cardata",
        "fordpass",
        "jlrincontrol",
        "kia_uvo",
        "mazda",
        "mbapi2020",
        "mg_saic",
        "myskoda",
        "ovms",
        "polestar_api",
        "porscheconnect",
        "smarthashtag",
        "stellantis_vehicles",
        "toyota",
        "volkswagencarnet",
    }
)
#: Custom integrations for cars that also report chargers or batteries.
_CUSTOM_MIXED = frozenset({"tesla_custom"})

_VIN = re.compile(r"[A-HJ-NPR-Z0-9]{13}[0-9]{4}")
_ENERGY_WORDS = re.compile(
    r"(?<![a-z])(?:wall ?connector|wall ?box|powerwall|charger|charging station"
    r"|charge ?point|evse|laadpaal|laadpunt|lader|home battery|thuisbatterij"
    r"|energy site|solar|inverter|omvormer)(?![a-z])"
)


def is_vin(value: object) -> bool:
    """A 17-character VIN: no I, O or Q, both letters and digits."""
    if not isinstance(value, str):
        return False
    value = value.strip().upper()
    return bool(_VIN.fullmatch(value)) and not value.isdigit()


def is_vehicle(
    domains: Iterable[str],
    categories: dict[str, list[str]],
    identifiers: Iterable[tuple[str, ...]],
    entity_domains: set[str],
    *,
    serial: str | None = None,
    name: str | None = None,
    model: str | None = None,
) -> bool:
    """Whether a device is a vehicle; ``categories`` are per integration."""
    vin = is_vin(serial) or any(is_vin(part) for i in identifiers for part in i[1:])
    located = "device_tracker" in entity_domains
    if vin and located:
        return True  # also a Dodge Charger
    if _ENERGY_WORDS.search(f"{name or ''} | {model or ''}".lower()):
        return False
    for domain in domains:
        if domain in _NOT_A_VEHICLE:
            continue
        found = categories.get(domain) or []
        if domain in _CUSTOM_MIXED or (
            CATEGORIES & set(found)
            and any(c.split(".")[0] == _ENERGY_CATEGORY for c in found)
        ):
            if vin or located:
                return True
        elif domain in _CUSTOM or CATEGORIES & set(found):
            return True
    return False
