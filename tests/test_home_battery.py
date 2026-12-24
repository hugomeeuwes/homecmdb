"""Home batteries, with entities as the real integrations make them.

Simulated: keys, device classes and units follow the sources of the core
integrations homewizard, enphase_envoy, powerwall, goodwe, sma and
teslemetry, and the documentation of indevolt and Marstek Venus.
"""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.energy import DeviceHints, detect_role
from custom_components.homecmdb.home_battery import BatteryEntity, read_battery


def S(key, unit=None, state=None, dc=None, domain="sensor"):
    """One entity."""
    return BatteryEntity(domain, key, dc, unit, state)


PLUG_IN = [  # homewizard, HWE-BAT
    S("total_energy_import_kwh", "kWh", "12.3", "energy"),
    S("total_energy_export_kwh", "kWh", "10.1", "energy"),
    S("cycles", None, "33"),
    S("state_of_charge_pct", "%", "64", "battery"),
]
ENCHARGE = [
    S("soc", "%", "81", "battery"),
    S("temperature", "°C", "20", "temperature"),
]
STORAGE = [  # fronius, a battery behind a SolarNet inverter
    S("state_of_charge", "%", "81", "battery"),
    S("capacity_designed", "Wh", "3500", "energy_storage"),
]
SOFAR = [  # health, power and level, no energy or capacity
    S("battery_power_total", "kW", "1.2", "power"),
    S("battery_state_of_charge_total", "%", "60", "battery"),
    S("battery_state_of_health_total", "%", "99"),
    S("off_grid_recovery_soc", "%", "20"),
    S("pv_power_total", "kW", "3", "power"),
]
MARSTEK = [  # no device classes, numbers per the entity reference
    S("battery_soc", "%", "55"),
    S("min_soc", "%", "11"),
    S("total_charging_energy", "kWh", "120"),
    S("total_discharging_energy", "kWh", "100"),
    S("battery_cycle_count", None, "41"),
    S("software_version", None, "154"),
    S("sn_code", None, "MVE123"),
]
INDEVOLT = [
    S("battery_pack_1_soc", "%", "10", "battery"),
    S("battery_soc", "%", "70", "battery"),
    S("rated_capacity", "kWh", "3.6", "energy_storage"),
    S("battery_pack_1_serial_number", None, "PACK1"),
]
HYBRID = [  # goodwe: names only
    S("battery_state_of_charge", "%", "42", "battery"),
    S("battery_state_of_health", "%", "97"),
    S("total_battery_charge", "kWh", "500", "energy"),
    S("total_battery_discharge", "kWh", "450", "energy"),
    S("pv1_power", "W", "900", "power"),
]


def test_facts() -> None:
    facts = read_battery(["homewizard"], PLUG_IN)
    assert facts.as_info() == {"battery_soc": "64", "battery_cycles": "33"}
    assert read_battery(["enphase_envoy"], ENCHARGE) is None
    assert read_battery(["enphase_envoy"], ENCHARGE, sure=True).soc == 81
    facts = read_battery(["sofar"], SOFAR)
    assert (facts.soc, facts.health, facts.solar) == (60, 99, True)
    facts = read_battery(["fronius"], STORAGE)
    assert (facts.soc, facts.capacity) == (81, 3.5)
    facts = read_battery(["marstek_modbus"], MARSTEK)
    assert (facts.soc, facts.cycles, facts.firmware) == (55, 41, "154")
    assert facts.serial_number == "MVE123" and facts.capacity is None
    facts = read_battery(["indevolt"], INDEVOLT)
    assert (facts.soc, facts.capacity) == (70, 3.6)
    assert facts.serial_number is None  # a pack's, not the battery's
    facts = read_battery(["goodwe"], HYBRID)
    assert (facts.soc, facts.health, facts.solar) == (42, 97, True)


@pytest.mark.parametrize(
    ("integrations", "entities"),
    [
        # Phone: level, health, cycles and power, but not storage.
        (
            ["mobile_app"],
            [
                S("battery_level", "%", "80", "battery"),
                S("battery_power", "W", "3", "power"),
                S("battery_cycle_count", None, "210"),
            ],
        ),
        (["zha"], [S("battery", "%", "90", "battery")]),
        # Laptop.
        (
            ["system_bridge"],
            [S("battery", "%", "90", "battery"), S("battery_power", "W", "9", "power")],
        ),
        (["shelly"], [S("battery", "%", "90", "battery"), S("t", "°C", "20")]),
        # Car: level, stored energy and charged energy.
        (
            ["teslemetry"],
            [
                S("charge_state_battery_level", "%", "70", "battery"),
                S("charge_state_battery_range", "km", "300", "distance"),
                S("energy_remaining", "kWh", "50", "energy_storage"),
            ],
        ),
        (
            ["volvo"],
            [
                S("battery", "%", "70", "battery"),
                S("battery_capacity", "kWh", "78", "energy_storage"),
                S("lock", domain="lock"),
            ],
        ),
        (
            ["nut"],
            [
                S("battery_charge", "%", "100", "battery"),
                S("ups_load", "%", "20"),
            ],
        ),
        # Electric bike with a large battery.
        (
            ["ebike"],
            [
                S("battery_level", "%", "60", "battery"),
                S("battery_capacity", "Wh", "750", "energy_storage"),
                S("total_distance", "km", "914", "distance"),
            ],
        ),
        # Robot mower or tool: a capacity, but a small one.
        (
            ["other"],
            [
                S("battery", "%", "70", "battery"),
                S("battery_capacity", "Wh", "120", "energy_storage"),
            ],
        ),
        # A plain energy meter.
        (["shelly"], [S("energy", "kWh", "12", "energy")]),
    ],
)
def test_other_batteries_stay_out(integrations, entities) -> None:
    assert read_battery(integrations, entities) is None


def _hints(integrations, name, model, entities):
    return DeviceHints(
        integrations,
        name,
        model=model,
        battery=read_battery(integrations, entities),
        sensor_classes={(e.device_class, None) for e in entities},
    )


@pytest.mark.parametrize(
    ("args", "role"),
    [
        ((["homewizard"], "Kelder", "Plug-In Battery", PLUG_IN), "battery"),
        ((["marstek_modbus"], "Kelder", "Venus E", MARSTEK), "battery"),
        ((["brand_new"], "Kelder", "X1", MARSTEK), "battery"),
        ((["sessy"], "DAEP", "Sessy", [S("soc", "%", "5", "battery")]), "battery"),
        ((["fronius"], "BYD HV", "BYD HV", STORAGE), "battery"),
        ((["zinvolt"], "Kelder", None, ENCHARGE), "battery"),
        ((["sofar"], "HYD 10KTL", "HYD 10KTL", SOFAR), "solar_inverter"),
        ((["goodwe"], "Zolder", "GW10K-ET", HYBRID), "solar_inverter"),
        ((["mqtt"], "Hybrid inverter", None, HYBRID), "solar_inverter"),
        ((["enphase_envoy"], "Envoy 1", "IQ Gateway", STORAGE), "solar_gateway"),
        ((["mqtt"], "MultiPlus Inverter Charger", None, []), "solar_inverter"),
        ((["easee"], "Garage charger", None, []), "ev_charger"),
        ((["marketplace"], "Some Wallbox", "integration", []), None),
    ],
)
def test_role(args, role) -> None:
    assert detect_role(_hints(*args)) == role


class Home:
    """Builds devices with entities in the registries."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.entries: dict[str, MockConfigEntry] = {}

    def device(self, domain, ident, name, entities, **kw):
        if (entry := self.entries.get(domain)) is None:
            entry = self.entries[domain] = MockConfigEntry(domain=domain)
            entry.add_to_hass(self.hass)
        device = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(domain, ident)},
            name=name,
            **kw,
        )
        for e in entities:
            ent = er.async_get(self.hass).async_get_or_create(
                e.domain,
                domain,
                f"{ident}_{e.key}",
                config_entry=entry,
                device_id=device.id,
                original_name=e.key,
                original_device_class=e.device_class,
                unit_of_measurement=e.unit,
            )
            attrs = {"unit_of_measurement": e.unit, "device_class": e.device_class}
            self.hass.states.async_set(
                ent.entity_id,
                e.state or "unknown",
                {k: v for k, v in attrs.items() if v},
            )
        return device

    def meter(self):
        return self.device(
            "dsmr",
            "4530",
            "Electricity Meter",
            [S("electricity_meter", "kWh", "1", "energy")],
        )

    async def setup(self):
        entry = MockConfigEntry(domain=DOMAIN)
        entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(entry.entry_id)
        await self.hass.async_block_till_done()
        manager = entry.runtime_data
        by_dev = {c.ha_device_id: c for c in manager.cis.values() if c.ha_device_id}
        rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
        return manager, by_dev, rels


async def test_battery_in_hybrid_inverter(hass: HomeAssistant) -> None:
    """GoodWe-like: the battery is a CI of its own, and stays at night."""
    home = Home(hass)
    meter = home.meter()
    inv = home.device(
        "goodwe",
        "SN1",
        "GoodWe",
        [*HYBRID, S("battery_bms_firmware_version", None, "2.1")],
        manufacturer="GoodWe",
        model="GW10K-ET",
    )
    none = home.device(  # the same sensors, but no battery installed
        "goodwe",
        "SN2",
        "GoodWe 2",
        [
            S(e.key, e.unit, "0" if e.unit in ("%", "kWh") else e.state, e.device_class)
            for e in HYBRID
        ],
        manufacturer="GoodWe",
        model="GW10K-ET",
    )
    manager, by_dev, rels = await home.setup()
    inverter, dsmr = by_dev[inv.id], by_dev[meter.id]
    assert inverter.energy_role == by_dev[none.id].energy_role == "solar_inverter"
    (battery,) = [c for c in manager.cis.values() if c.derived_from]
    assert battery.derived_from == inverter.ci_id
    assert (battery.energy_role, battery.ci_class) == ("battery", "energy_device")
    assert battery.name == "Home battery (GoodWe)"
    assert battery.firmware == "2.1"
    assert battery.model is None  # the inverter's model is not the battery's
    assert battery.energy == {"battery_soc": "42", "battery_health": "97"}
    assert (battery.ci_id, "connected_to", inverter.ci_id) in rels
    assert (inverter.ci_id, "connected_to", dsmr.ci_id) in rels
    assert (by_dev[none.id].ci_id, "connected_to", dsmr.ci_id) not in rels

    for state in hass.states.async_all("sensor"):
        if "goodwe" in state.entity_id:
            hass.states.async_set(state.entity_id, "unavailable", state.attributes)
    manager.async_rebuild()
    assert manager.cis[battery.ci_id].derived_from == inverter.ci_id


async def test_batteries_behind_gateways(hass: HomeAssistant) -> None:
    """Enphase and Powerwall: batteries hang off the gateway, that off the meter."""
    home = Home(hass)
    meter = home.meter()
    envoy = home.device(
        "enphase_envoy",
        "1",
        "Envoy 1",
        [S("aggregated_soc", "%", "80", "battery"), STORAGE[1]],
        model="IQ Gateway",
    )
    encharge = home.device(
        "enphase_envoy",
        "2",
        "Encharge 2",
        [*ENCHARGE, S("reserve_soc", "%", "15", "battery")],
        manufacturer="Enphase",
        model="Encharge",
        sw_version="2.6",
        via_device_id=envoy.id,
    )
    gateway = home.device(
        "powerwall",
        "g",
        "Home",
        [S("charge", "%", "20", "battery")],
        model="PowerWall 2 (GW1)",
    )
    pack = home.device(
        "powerwall",
        "g_1",
        "Home TG1",
        [
            S("battery_capacity", "kWh", "13.5", "energy_storage"),
            S("battery_remaining", "kWh", "6.7", "energy_storage"),
            S("battery_import", "kWh", "900", "energy"),
            S("battery_export", "kWh", "800", "energy"),
        ],
        model="PowerWall 2 (2012170)",
        via_device_id=gateway.id,
    )
    manager, by_dev, rels = await home.setup()
    roles = [by_dev[d.id].energy_role for d in (envoy, encharge, gateway, pack)]
    assert roles == ["solar_gateway", "battery", "battery_gateway", "battery"]
    assert not any(c.derived_from for c in manager.cis.values())
    assert by_dev[pack.id].energy == {"battery_capacity": "13.5"}
    assert by_dev[encharge.id].energy["battery_soc"] == "81"
    assert by_dev[encharge.id].firmware == "2.6"
    dsmr = by_dev[meter.id].ci_id
    for child, parent in ((encharge, envoy), (pack, gateway)):
        child_id, parent_id = by_dev[child.id].ci_id, by_dev[parent.id].ci_id
        assert (child_id, "connected_to", parent_id) in rels
        assert (parent_id, "connected_to", dsmr) in rels
        assert (child_id, "connected_to", dsmr) not in rels


async def test_empty_home_battery_is_no_problem(hass: HomeAssistant) -> None:
    """1 % is normal for a home battery, not for a door sensor."""
    home = Home(hass)
    battery = home.device(
        "marstek_modbus",
        "m",
        "Marstek",
        [S("battery_soc", "%", "1", "battery"), *MARSTEK[2:]],
        model="Venus E",
    )
    # MQTT devices share one entry: no relation between these two.
    home.device("mqtt", "i", "Inverter", [S("power", "W", "1", "power")])
    door = home.device("zha", "d", "Door", [S("battery", "%", "1", "battery")])
    manager, by_dev, rels = await home.setup()
    ci = by_dev[battery.id]
    assert ci.energy_role == "battery" and ci.serial_number == "MVE123"
    assert not any(r[0] == ci.ci_id for r in rels)
    manager.problems.async_evaluate()
    low = [
        p.ci_ids for p in manager.problems.problems.values() if p.rule == "battery_low"
    ]
    assert low == [[by_dev[door.id].ci_id]]
    storage = {b["ci_id"]: b["storage"] for b in manager.problems.batteries}
    assert storage == {ci.ci_id: True, by_dev[door.id].ci_id: False}
