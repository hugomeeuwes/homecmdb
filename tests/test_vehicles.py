"""Cars and e-bikes are vehicles; chargers and batteries are not."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
)

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.vehicles import is_vehicle, is_vin

VIN = "5YJ3E1EA7KF000316"
CARS = {"cars": ["vehicles_transport.cars_evs"]}
MIXED = {"mixed": ["vehicles_transport.cars_evs", "energy.solar_batteries"]}


def test_vin() -> None:
    assert is_vin(VIN) and is_vin(VIN.lower())
    assert not is_vin("12345678901234567")  # only digits
    assert not is_vin("5YJ3E1EA7KFO00316")  # the letter O
    assert not is_vin(VIN[:-1]) and not is_vin(None)


def test_rules() -> None:
    """By category or list; mixed integrations need proof per device."""
    assert is_vehicle(["cars"], CARS, {("cars", "1")}, {"sensor"})
    assert is_vehicle(["bosch_ebike"], {}, {("bosch_ebike", "x")}, {"sensor"})
    assert is_vehicle(["mixed"], MIXED, {("mixed", VIN)}, {"sensor"})
    site = {("mixed", "1234567")}
    assert not is_vehicle(["mixed"], MIXED, site, {"sensor"}, name="Home")
    for name in ("Powerwall 3", "Wall Connector", "Laadpaal", "My Wallbox"):
        assert not is_vehicle(["cars"], CARS, {("cars", "1")}, {"sensor"}, name=name)
    # Any other integration: a VIN and a location.
    assert is_vehicle(["other"], {}, {("other", VIN)}, {"device_tracker"})
    assert is_vehicle(["other"], {}, set(), {"device_tracker"}, serial=VIN)
    assert is_vehicle(
        ["other"], {}, set(), {"device_tracker"}, serial=VIN, model="Charger"
    )
    assert not is_vehicle(["other"], {}, {("other", VIN)}, {"sensor"})
    assert not is_vehicle(["other"], {}, {("other", "a")}, {"device_tracker"})
    assert not is_vehicle(
        ["citybikes"],
        {"citybikes": ["vehicles_transport.bikes_scooters"]},
        set(),
        set(),
    )


async def test_class_in_the_inventory(hass: HomeAssistant) -> None:
    """A car with a media player and a battery; its charger; own choice."""
    mock_integration(
        hass, MockModule("carbrand", partial_manifest={"categories": MIXED["mixed"]})
    )
    src = MockConfigEntry(domain="carbrand")
    src.add_to_hass(hass)
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)

    def device(ident: str, name: str, *domains: str) -> str:
        made = dev_reg.async_get_or_create(
            config_entry_id=src.entry_id,
            identifiers={("carbrand", ident)},
            name=name,
            manufacturer="Carbrand",
        )
        for domain in domains:
            ent_reg.async_get_or_create(
                domain,
                "carbrand",
                f"{ident}-{domain}",
                config_entry=src,
                device_id=made.id,
                original_device_class="battery" if domain == "sensor" else None,
            )
        return made.id

    car = device(VIN, "My car", "media_player", "device_tracker", "switch", "sensor")
    charger = device("77", "Wall Connector", "sensor")
    battery = device("78", "Powerwall", "sensor")
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    cis = {c.ha_device_id: c for c in manager.cis.values()}
    assert cis[car].ci_class == "vehicle"
    assert cis[car].energy_role is None
    assert (cis[charger].ci_class, cis[charger].energy_role) == (
        "energy_device",
        "ev_charger",
    )
    assert (cis[battery].ci_class, cis[battery].energy_role) == (
        "energy_device",
        "battery",
    )
    manager.async_set_override(cis[car].ci_id, "ci_class", "client")
    manager.async_rebuild()
    assert manager.cis[cis[car].ci_id].ci_class == "client"
