"""Tests for building the inventory from HA registries."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import (
    CONF_EXCLUDED_INTEGRATIONS,
    DOMAIN,
    SOURCE_HA,
    SOURCE_MANUAL,
)


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _ci_for(entry: MockConfigEntry, device_id: str):
    return next(
        c for c in entry.runtime_data.cis.values() if c.ha_device_id == device_id
    )


async def test_devices_become_cis(hass: HomeAssistant) -> None:
    """Device fields, area, floor, labels, interfaces and relations are mapped."""
    dev_reg = dr.async_get(hass)
    floor = fr.async_get(hass).async_create("Begane grond")
    area = ar.async_get(hass).async_create("Woonkamer", floor_id=floor.floor_id)
    label = lr.async_get(hass).async_create("Kritiek")

    zha = MockConfigEntry(domain="zha")
    zha.add_to_hass(hass)
    opn = MockConfigEntry(domain="opnsense")
    opn.add_to_hass(hass)

    coordinator = dev_reg.async_get_or_create(
        config_entry_id=zha.entry_id,
        identifiers={("zha", "coordinator")},
        name="Zigbee coordinator",
    )
    lamp = dev_reg.async_get_or_create(
        config_entry_id=zha.entry_id,
        identifiers={("zha", "lamp")},
        connections={(dr.CONNECTION_ZIGBEE, "00:11:22:33:44:55:66:77")},
        manufacturer="Signify",
        model="LCT015",
        sw_version="1.2.3",
        name="Lamp",
        via_device=("zha", "coordinator"),
    )
    dev_reg.async_update_device(lamp.id, area_id=area.id, labels={label.label_id})
    router = dev_reg.async_get_or_create(
        config_entry_id=opn.entry_id,
        identifiers={("opnsense", "fw")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")},
        name="OPNsense",
        configuration_url="https://192.168.1.1",
    )
    er.async_get(hass).async_get_or_create(
        "update", "opnsense", "fw_update", config_entry=opn, device_id=router.id
    )

    entry = await _setup(hass)
    manager = entry.runtime_data

    lamp_ci = _ci_for(entry, lamp.id)
    assert lamp_ci.ci_class == "iot_device"
    assert lamp_ci.manufacturer == "Signify"
    assert lamp_ci.firmware == "1.2.3"
    assert lamp_ci.area == "Woonkamer"
    assert lamp_ci.floor == "Begane grond"
    assert lamp_ci.labels == ["Kritiek"]
    assert lamp_ci.interfaces[0].kind == "zigbee"
    assert lamp_ci.sources["manufacturer"] == SOURCE_HA

    router_ci = _ci_for(entry, router.id)
    assert router_ci.ci_class == "network_device"
    assert router_ci.interfaces[0].kind == "mac"
    assert router_ci.capabilities == ["firmware_update"]
    assert router_ci.configuration_url == "https://192.168.1.1"

    coord_ci = _ci_for(entry, coordinator.id)
    rels = [(r.from_ci, r.to_ci, r.type) for r in manager.relationships]
    assert (lamp_ci.ci_id, coord_ci.ci_id, "connected_to") in rels

    assert hass.states.get("sensor.homecmdb_configuration_items").state == str(
        len(manager.cis)
    )


async def test_supervisor_and_service_classes(hass: HomeAssistant) -> None:
    """Supervisor apps, OS and service devices get the right class."""
    dev_reg = dr.async_get(hass)
    hassio = MockConfigEntry(domain="hassio")
    hassio.add_to_hass(hass)
    app = dev_reg.async_get_or_create(
        config_entry_id=hassio.entry_id,
        identifiers={("hassio", "a0d7b954_vaultwarden")},
        name="Vaultwarden",
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    os_dev = dev_reg.async_get_or_create(
        config_entry_id=hassio.entry_id,
        identifiers={("hassio", "OS")},
        name="Home Assistant Operating System",
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    other = MockConfigEntry(domain="sun")
    other.add_to_hass(hass)
    sun = dev_reg.async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("sun", "sun")},
        name="Sun",
        entry_type=dr.DeviceEntryType.SERVICE,
    )

    entry = await _setup(hass)
    assert _ci_for(entry, app.id).ci_class == "application"
    assert _ci_for(entry, os_dev.id).ci_class == "operating_system"
    assert _ci_for(entry, sun.id).ci_class == "service"


async def test_live_updates_and_removed_devices(hass: HomeAssistant, freezer) -> None:
    """Registry changes update CIs; removed devices are kept but flagged."""
    dev_reg = dr.async_get(hass)
    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("esphome", "x")}, name="Sensor"
    )
    entry = await _setup(hass)
    ci = _ci_for(entry, device.id)

    dev_reg.async_update_device(device.id, name_by_user="Keukensensor")
    freezer.tick(11)
    await hass.async_block_till_done()
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert entry.runtime_data.cis[ci.ci_id].name == "Keukensensor"

    dev_reg.async_remove_device(device.id)
    freezer.tick(11)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    kept = entry.runtime_data.cis[ci.ci_id]
    assert kept.present_in_ha is False
    assert hass.states.get("sensor.homecmdb_configuration_items").state == "0"


async def test_manual_override_wins_and_persists(
    hass: HomeAssistant, hass_storage
) -> None:
    """Manual values are not overwritten by HA and survive a reload."""
    dev_reg = dr.async_get(hass)
    src = MockConfigEntry(domain="shelly")
    src.add_to_hass(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("shelly", "plug")},
        name="Plug",
        model="Plug S",
    )
    entry = await _setup(hass)
    ci_id = _ci_for(entry, device.id).ci_id
    entry.runtime_data.async_set_override(ci_id, "model", "Shelly Plug S Gen3")
    entry.runtime_data.async_set_override(ci_id, "ci_class", "hardware")

    dev_reg.async_update_device(device.id, model="Plug S v2")
    entry.runtime_data.async_rebuild()
    ci = entry.runtime_data.cis[ci_id]
    assert ci.model == "Shelly Plug S Gen3"
    assert ci.ci_class == "hardware"
    assert ci.sources["model"] == SOURCE_MANUAL

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass_storage["homecmdb.inventory"]["data"]["records"][ci_id][
        "overrides"
    ] == {
        "model": "Shelly Plug S Gen3",
        "ci_class": "hardware",
    }
    reloaded = entry.runtime_data.cis[ci_id]  # same stable ci_id after reload
    assert reloaded.model == "Shelly Plug S Gen3"


async def test_excluded_integrations(hass: HomeAssistant) -> None:
    """Devices from excluded integrations are left out."""
    dev_reg = dr.async_get(hass)
    src = MockConfigEntry(domain="tuya")
    src.add_to_hass(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("tuya", "t")}, name="Tuya"
    )
    entry = await _setup(hass, {CONF_EXCLUDED_INTEGRATIONS: ["tuya"]})
    assert all(c.ha_device_id != device.id for c in entry.runtime_data.cis.values())


async def test_websocket_inventory(hass: HomeAssistant, hass_ws_client) -> None:
    """The panel API returns CIs and relationships."""
    await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/inventory"})
    msg = await client.receive_json()
    assert msg["success"]
    assert {"cis", "relationships"} <= msg["result"].keys()


async def test_home_assistant_machine_links(hass: HomeAssistant) -> None:
    """Supervisor devices stack on the host; the Zigbee stick hangs off it."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.homecmdb.const import DOMAIN

    dev_reg = dr.async_get(hass)

    def device(domain: str, ident: str, name: str, via=None):
        src = MockConfigEntry(domain=domain)
        src.add_to_hass(hass)
        return dev_reg.async_get_or_create(
            config_entry_id=src.entry_id,
            identifiers={(domain, ident)},
            name=name,
            via_device=via,
        )

    host = device("hassio", "host", "Home Assistant Host")
    os_dev = device("hassio", "OS", "Home Assistant Operating System")
    app = device("hassio", "a0d7b954_vaultwarden", "Vaultwarden")
    stick = device(
        "homeassistant_sky_connect", "serial1", "Home Assistant Connect ZBT-1"
    )
    coord = device("zha", "00:11", "ZBT-1 coordinator")
    bulb = device("zha", "00:22", "Bulb", via=("zha", "00:11"))

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    ci = {c.ha_device_id: c.ci_id for c in manager.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (ci[os_dev.id], "runs_on", ci[host.id]) in rels
    assert (ci[app.id], "runs_on", ci[os_dev.id]) in rels
    assert (ci[stick.id], "connected_to", ci[host.id]) in rels
    assert (ci[coord.id], "connected_to", ci[stick.id]) in rels
    assert (ci[bulb.id], "connected_to", ci[coord.id]) in rels


async def test_names_are_cleaned(hass: HomeAssistant) -> None:
    """Control characters and extra spaces are removed from names."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.homecmdb.const import DOMAIN

    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("esphome", "n")},
        name="  \f\fgarden  node\n",
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    ci = next(c for c in entry.runtime_data.cis.values() if c.ha_device_id == device.id)
    assert ci.name == "garden node"


async def test_edit_fields_from_panel(hass: HomeAssistant, hass_ws_client) -> None:
    """The panel can set and clear several fields of a CI at once."""
    dev_reg = dr.async_get(hass)
    src = MockConfigEntry(domain="shelly")
    src.add_to_hass(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("shelly", "plug")},
        name="Plug",
        model="Plug S",
    )
    entry = await _setup(hass)
    ci_id = _ci_for(entry, device.id).ci_id
    client = await hass_ws_client(hass)

    await client.send_json_auto_id(
        {
            "type": "homecmdb/set_overrides",
            "ci_id": ci_id,
            "values": {"name": " Keuken stekker ", "ci_class": "iot_device"},
        }
    )
    assert (await client.receive_json())["success"]
    ci = entry.runtime_data.cis[ci_id]
    assert ci.name == "Keuken stekker"
    assert ci.sources["name"] == SOURCE_MANUAL

    await client.send_json_auto_id(
        {"type": "homecmdb/set_overrides", "ci_id": ci_id, "values": {"name": None}}
    )
    assert (await client.receive_json())["success"]
    ci = entry.runtime_data.cis[ci_id]
    assert ci.name == "Plug"
    assert ci.sources["name"] == SOURCE_HA
    assert ci.sources["ci_class"] == SOURCE_MANUAL

    await client.send_json_auto_id(
        {
            "type": "homecmdb/set_overrides",
            "ci_id": ci_id,
            "values": {"ci_class": "nope"},
        }
    )
    assert not (await client.receive_json())["success"]
