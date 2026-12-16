"""Energy equipment: smart meter behind a P1 reader, M-Bus meters, solar."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import CONF_ENERGY_ENABLED, DOMAIN
from custom_components.homecmdb.energy import (
    DeviceHints,
    decode_equipment_id,
    detect_role,
    format_protocol,
    parse_meter_model,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ISKRA 2M550T-1012", ("Iskra", "2M550T-1012")),
        ("/ISK5\\2M550T-1012", ("Iskra", "2M550T-1012")),
        ("/Ene5\\T210-D ESMR5.0", ("Sagemcom", "T210-D ESMR5.0")),
        ("Kaifa MA105", ("Kaifa", "MA105")),
        ("XYZ 123", (None, "XYZ 123")),
        ("unknown", (None, None)),
    ],
)
def test_parse_meter_model(text, expected) -> None:
    assert parse_meter_model(text) == expected


def test_decode_and_protocol() -> None:
    hex_id = b"E0047000097263015".hex()
    assert decode_equipment_id(hex_id) == "E0047000097263015"
    assert decode_equipment_id("E0047000097263015") == "E0047000097263015"
    assert decode_equipment_id("unavailable") is None
    assert format_protocol("50") == "DSMR 5.0"
    assert format_protocol("5B") == "DSMR 5B"
    assert format_protocol("ESMR 5.0") == "ESMR 5.0"


@pytest.mark.parametrize(
    ("hints", "role"),
    [
        (
            DeviceHints(["enphase_envoy"], "Envoy 1221", model="IQ Gateway"),
            "solar_gateway",
        ),
        (
            DeviceHints(["enphase_envoy"], "Inverter 1", model="Inverter"),
            "solar_inverter",
        ),
        (DeviceHints(["enphase_envoy"], "Encharge 1", model="Encharge"), "battery"),
        (DeviceHints(["apsystems"], "Dak", model="EZ1-M"), "micro_inverter"),
        (DeviceHints(["mqtt"], "OpenDTU", model="OpenDTU"), "solar_gateway"),
        (DeviceHints(["mqtt"], "HM-800", model="HM-800"), None),
        (DeviceHints(["easee"], "Laadpaal", model="Home"), "ev_charger"),
        (DeviceHints(["mqtt"], "Kelder", model="Plug-In Battery"), "battery"),
        (
            DeviceHints(
                ["daikin"], "Airco", model="Inverter", entity_domains={"climate"}
            ),
            None,
        ),
        (DeviceHints(["homewizard"], "Gas meter", model="Wi-Fi P1 Meter"), "gas_meter"),
        (
            DeviceHints(
                ["homewizard"], "Wi-Fi kWh Meter", model="HWE-KWH1", has_mac=True
            ),
            "energy_monitor",
        ),
        (DeviceHints(["hue"], "Lamp", model="LCT001"), None),
        (
            DeviceHints(
                ["shelly"],
                "Sensor",
                model="H&T",
                sensor_classes={("battery", "measurement")},
            ),
            None,
        ),
    ],
)
def test_detect_role(hints, role) -> None:
    assert detect_role(hints) == role


def _device(hass, dev_reg, entry, ident, name, **kw):
    return dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(entry.domain, ident)},
        name=name,
        **kw,
    )


def _sensor(hass, ent_reg, entry, device, key, state, **kw):
    ent = ent_reg.async_get_or_create(
        "sensor",
        entry.domain,
        f"{device.id}_{key}",
        config_entry=entry,
        device_id=device.id,
        translation_key=key,
        **kw,
    )
    hass.states.async_set(ent.entity_id, state)
    return ent


async def _setup(hass: HomeAssistant, options=None):
    entry = MockConfigEntry(domain=DOMAIN, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_p1_reader_gets_meter_and_gas_meter_hangs_off_it(
    hass: HomeAssistant,
) -> None:
    """HomeWizard-like: P1 dongle reports the meter; gas meter via the dongle."""
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    src = MockConfigEntry(domain="homewizard")
    src.add_to_hass(hass)
    p1 = _device(
        hass,
        dev_reg,
        src,
        "5c2faf000001",
        "P1 meter",
        manufacturer="HomeWizard",
        model="Wi-Fi P1 Meter",
        connections={(dr.CONNECTION_NETWORK_MAC, "5c:2f:af:00:00:01")},
    )
    _sensor(hass, ent_reg, src, p1, "meter_model", "ISKRA 2M550T-1012")
    _sensor(hass, ent_reg, src, p1, "unique_meter_id", b"E0047000097263015".hex())
    _sensor(hass, ent_reg, src, p1, "dsmr_version", "50")
    gas = _device(
        hass,
        dev_reg,
        src,
        "G0012",
        "Gas meter",
        manufacturer="HomeWizard",
        model="Wi-Fi P1 Meter",
        serial_number=b"G0012345".hex(),
        via_device=("homewizard", "5c2faf000001"),
    )

    manager = await _setup(hass)
    by_dev = {c.ha_device_id: c for c in manager.cis.values()}
    reader, gas_ci = by_dev[p1.id], by_dev[gas.id]
    assert reader.energy_role == "p1_reader"
    assert reader.ci_class == "energy_device"
    meter = next(c for c in manager.cis.values() if c.derived_from == reader.ci_id)
    assert meter.energy_role == "electricity_meter"
    assert (meter.manufacturer, meter.model) == ("Iskra", "2M550T-1012")
    assert meter.serial_number == "E0047000097263015"
    assert meter.energy["protocol"] == "DSMR 5.0"
    assert meter.present_in_ha and meter.ha_device_id is None
    assert gas_ci.energy_role == "gas_meter"
    assert gas_ci.serial_number == "G0012345"
    assert gas_ci.manufacturer is None  # not made by HomeWizard
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (reader.ci_id, "reads", meter.ci_id) in rels
    assert (gas_ci.ci_id, "connected_to", meter.ci_id) in rels
    assert (gas_ci.ci_id, "connected_to", reader.ci_id) not in rels

    # The derived meter keeps its id and accepts own values.
    manager.async_set_override(meter.ci_id, "name", "Meterkast")
    manager.async_rebuild()
    again = manager.cis[meter.ci_id]
    assert again.name == "Meterkast" and again.derived_from == reader.ci_id
    assert sum(1 for c in manager.cis.values() if c.derived_from) == 1


async def test_dsmr_meters_link_by_config_entry(hass: HomeAssistant) -> None:
    """DSMR (serial cable): meter devices with hex serials, gas on M-Bus."""
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    src = MockConfigEntry(
        domain="dsmr", data={"dsmr_version": "5", "port": "/dev/ttyUSB0"}
    )
    src.add_to_hass(hass)
    elec = _device(hass, dev_reg, src, b"E0047000097263015".hex(), "Electricity Meter")
    _sensor(hass, ent_reg, src, elec, "electricity_used_tariff_1", "1234.5")
    gas = _device(hass, dev_reg, src, b"G0012345".hex(), "Gas Meter")
    _sensor(hass, ent_reg, src, gas, "gas_meter_reading", "456.7")

    manager = await _setup(hass)
    by_dev = {c.ha_device_id: c for c in manager.cis.values()}
    e_ci, g_ci = by_dev[elec.id], by_dev[gas.id]
    assert e_ci.energy_role == "electricity_meter"
    assert e_ci.serial_number == "E0047000097263015"
    # Meter code E0047 is a Sagemcom XS210 (dsmr-info table).
    assert (e_ci.manufacturer, e_ci.model) == ("Sagemcom", "XS210 ESMR5")
    assert e_ci.energy["meter_code"] == "E0047"
    assert e_ci.energy["phases"] == "1"
    assert g_ci.energy["protocol"] == "DSMR 5"
    assert e_ci.energy["p1_connection"] == "USB /dev/ttyUSB0"
    assert e_ci.transport == "p1"
    assert g_ci.energy_role == "gas_meter"
    assert g_ci.transport == "mbus"
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (g_ci.ci_id, "connected_to", e_ci.ci_id) in rels
    assert not any(c.derived_from for c in manager.cis.values())


async def test_micro_inverters_and_module_off(hass: HomeAssistant) -> None:
    """Inverters under a gateway are micro inverters; the module can be off."""
    dev_reg = dr.async_get(hass)
    src = MockConfigEntry(domain="enphase_envoy")
    src.add_to_hass(hass)
    gw = _device(
        hass,
        dev_reg,
        src,
        "1221",
        "Envoy 1221",
        manufacturer="Enphase",
        model="IQ Gateway",
    )
    inv = _device(
        hass,
        dev_reg,
        src,
        "4821",
        "Inverter 4821",
        manufacturer="Enphase",
        model="Inverter",
        via_device=("enphase_envoy", "1221"),
    )
    manager = await _setup(hass)
    by_dev = {c.ha_device_id: c for c in manager.cis.values()}
    assert by_dev[gw.id].energy_role == "solar_gateway"
    assert by_dev[inv.id].energy_role == "micro_inverter"
    assert by_dev[inv.id].ci_class == "energy_device"

    hass.config_entries.async_update_entry(
        manager.entry, options={CONF_ENERGY_ENABLED: False}
    )
    await hass.async_block_till_done()
    manager = manager.entry.runtime_data
    manager.async_rebuild()
    by_dev = {c.ha_device_id: c for c in manager.cis.values()}
    assert by_dev[inv.id].energy_role is None


async def test_esphome_slimmelezer(hass: HomeAssistant) -> None:
    """ESPHome DSMR: no translation keys; the entity names tell the meter."""
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    dongle = _device(
        hass,
        dev_reg,
        src,
        "slimmelezer",
        "SlimmeLezer",
        manufacturer="Espressif",
        model="d1_mini",
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:00:00:02")},
    )
    for name, state in (
        ("DSMR Identification", "/ISK5\\2M550T-1012"),
        ("DSMR Version", "50"),
        ("Gas equipment id", "G0012"),
    ):
        ent = ent_reg.async_get_or_create(
            "sensor",
            "esphome",
            f"aabbcc-text_sensor-{name}",
            config_entry=src,
            device_id=dongle.id,
            original_name=name,
        )
        hass.states.async_set(ent.entity_id, state)
    ent = ent_reg.async_get_or_create(
        "sensor",
        "esphome",
        "aabbcc-text_sensor-p1_version",
        config_entry=src,
        device_id=dongle.id,
        original_name="P1 Version",
    )
    hass.states.async_set(ent.entity_id, "50")

    manager = await _setup(hass)
    reader = next(c for c in manager.cis.values() if c.ha_device_id == dongle.id)
    assert reader.energy_role == "p1_reader"
    meter = next(c for c in manager.cis.values() if c.derived_from == reader.ci_id)
    assert (meter.manufacturer, meter.model) == ("Iskra", "2M550T-1012")
    assert meter.energy["protocol"] == "DSMR 5.0"
    assert meter.serial_number is None  # gas equipment id is not the meter's
