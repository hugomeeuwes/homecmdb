"""UPSes, and meter readers and chargers of more brands (simulated)."""

import pytest
from homeassistant.core import HomeAssistant

from custom_components.homecmdb.energy import DeviceHints, detect_role
from custom_components.homecmdb.ups import read_ups

from .test_home_battery import Home, S

NUT = [
    S("battery_charge", "%", "12", "battery"),
    S("battery_runtime", "s", "1530", "duration"),
    S("battery_runtime_low", "s", "120", "duration"),
    S("ups_load", "%", "23"),
    S("ups_load_high", "%", "140"),
    S("ups_status", None, "OB DISCHRG"),
    S("ups_status_display", None, "On Battery, Battery Discharging"),
    S("ups_realpower_nominal", "W", "390", "power"),
    S("battery_mfr_date", None, "2024/05/01"),
]


def test_read_ups() -> None:
    assert read_ups(["nut"], NUT).as_info() == {
        "ups_status": "On Battery, Battery Discharging",
        "ups_runtime": "25.5",
        "ups_load": "23",
        "ups_rating": "390",
        "ups_battery_date": "2024/05/01",
    }
    apc = [
        S("battery", "%", "100", "battery"),
        S("time_left", "min", "45", "duration"),
        S("load_capacity", "%", "9"),
        S("status", None, "ONLINE"),
    ]
    assert read_ups(["apcupsd"], apc).runtime == 45
    assert read_ups(["other_brand"], apc) is not None
    # NUT with only the entities that are on by default.
    assert read_ups(["nut"], NUT[:1]).as_info() == {}


@pytest.mark.parametrize(
    ("integrations", "entities"),
    [
        (["nut"], [S("outlet_1_power", "W", "20", "power")]),  # a power strip
        (["mobile_app"], NUT[:1]),
        # A laptop knows its time left, but no load of a UPS.
        (["other"], [NUT[0], S("battery_time_remaining", "min", "80", "duration")]),
        # Parcels delivered by a company called UPS.
        (["mail"], [S("ups_delivered", "packages", "2"), S("ups_packages")]),
    ],
)
def test_not_a_ups(integrations, entities) -> None:
    assert read_ups(integrations, entities) is None


@pytest.mark.parametrize(
    ("integration", "name", "model", "role"),
    [
        ("blue_current", "BCU101", "HIDDEN", "ev_charger"),
        ("v2c", "EVSE 192.0.2.3", "Trydan", "ev_charger"),
        ("nexblue", "NexBlue Smart Meter", None, "energy_monitor"),
        ("lektrico", "Meter", "EM", "energy_monitor"),
        ("mqtt", "Zappi", None, "ev_charger"),
        ("iometer", "IOmeter", "IOmeter", "meter_reader"),
        ("youless", "youless", "LS120", "meter_reader"),
        ("earn_e_p1", "EARN-E", "X", "p1_reader"),
        ("iskra", "WM3M4", "WM3M4", "energy_monitor"),
        ("saj", "SAJ", "R5", "solar_inverter"),
        ("enphase_envoy", "Enpower 1", "Enpower", None),
        ("enphase_envoy", "Collar 1", "IQ Meter Collar", None),
    ],
)
def test_more_brands(integration, name, model, role) -> None:
    assert detect_role(DeviceHints([integration], name, model=model)) == role


async def test_ups_ci_and_low_battery(hass: HomeAssistant) -> None:
    home = Home(hass)
    ups = home.device("nut", "u", "Rack", NUT, manufacturer="EATON", model="Ellipse")
    manager, by_dev, _ = await home.setup()
    ci = by_dev[ups.id]
    assert (ci.energy_role, ci.ci_class) == ("ups", "energy_device")
    assert ci.energy["ups_runtime"] == "25.5"
    assert not any(c.derived_from for c in manager.cis.values())
    manager.problems.async_evaluate()
    rules = [p.rule for p in manager.problems.problems.values()]
    assert "battery_low" in rules


async def test_infrared_reader_gets_its_meter(hass: HomeAssistant) -> None:
    home = Home(hass)
    reader = home.device(
        "iometer",
        "i",
        "IOmeter",
        [S("meter_number", None, "1ISK0000000000")],
        manufacturer="IOmeter GmbH",
        model="IOmeter",
    )
    from homeassistant.helpers import entity_registry as er

    reg = er.async_get(hass)
    (entry,) = er.async_entries_for_device(reg, reader.id)
    reg.async_update_entity(entry.entity_id, translation_key="meter_number")
    manager, by_dev, rels = await home.setup()
    (meter,) = [c for c in manager.cis.values() if c.derived_from]
    assert meter.energy_role == "electricity_meter"
    assert meter.serial_number == "1ISK0000000000"
    assert meter.transport is None  # not over a P1 cable
    assert (by_dev[reader.id].ci_id, "reads", meter.ci_id) in rels
