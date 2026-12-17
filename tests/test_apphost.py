"""Programs that HA talks to run on the machine at their address."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.apphost import entry_host, is_local, is_software
from custom_components.homecmdb.const import DOMAIN


def test_helpers() -> None:
    assert entry_host({"host": "192.168.1.50"}) == "192.168.1.50"
    assert entry_host({"url": "http://Media.lan:8096/"}) == "media.lan"
    assert entry_host({"host": "box.local:8080"}) == "box.local"
    assert entry_host({"token": "x"}) is None
    assert is_local("192.168.1.5") and is_local("media.lan") and is_local("box")
    assert not is_local("api.example.com") and not is_local("8.8.8.8")
    assert is_software(["plexlike"], "Acme", {"plexlike": "service"}, {})
    assert is_software(["kodi"], "Kodi", {}, {})
    assert is_software(["x"], "Media Center", {}, {"x": "Media Center"})
    assert not is_software(["tv"], "Acme", {"tv": "device"}, {"tv": "TV"})


async def _setup(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _program(hass: HomeAssistant, domain: str, host: str, name: str):
    src = MockConfigEntry(domain=domain, data={"host": host, "port": 8080})
    src.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={(domain, f"{domain}-{host}")},
        manufacturer=domain.capitalize(),
        name=name,
    )


async def test_program_runs_on_network_machine(hass: HomeAssistant) -> None:
    """The program's device is an application on the machine the router sees."""
    manager = await _setup(hass)
    mac = "d8:3a:dd:00:00:01"
    manager.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="router"),
            clients={
                mac: NetworkClient(
                    mac=mac,
                    ips=["192.168.1.50"],
                    hostname="mediabox",
                    vendor="Raspberry Pi Trading Ltd",
                    online=True,
                )
            },
        )
    )
    device = _program(hass, "mediaplayer", "192.168.1.50", "Player (mediabox)")
    manager.async_rebuild()

    app = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    box = next(c for c in manager.cis.values() if c.hostname == "mediabox")
    assert app.ci_id != box.ci_id
    assert app.ci_class == "application"
    assert box.ci_class == "hardware"
    assert box.manufacturer == "Raspberry Pi Trading Ltd"
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (app.ci_id, "runs_on", box.ci_id) in rels
    assert not any(
        {s.ci_a, s.ci_b} == {app.ci_id, box.ci_id} for s in manager.suggestions
    )


async def test_program_without_known_machine(hass: HomeAssistant) -> None:
    """No CI at the address: a machine is made for it, and goes when the
    router later finds the real one (edits are kept)."""
    manager = await _setup(hass)
    device = _program(hass, "mediaplayer", "192.168.1.60", "Player")
    manager.async_rebuild()
    app = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    rel = next(r for r in manager.relationships if r.from_ci == app.ci_id)
    made = manager.cis[rel.to_ci]
    assert rel.type == "runs_on"
    assert made.ci_class == "hardware" and made.ip_addresses == ["192.168.1.60"]
    assert made.derived_from == app.ci_id
    manager.async_set_override(made.ci_id, "area", "Woonkamer")
    manager.async_rebuild()
    assert made.ci_id in manager.cis  # stable

    mac = "d8:3a:dd:00:00:02"
    manager.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="router"),
            clients={mac: NetworkClient(mac=mac, ips=["192.168.1.60"], online=True)},
        )
    )
    assert made.ci_id not in manager.cis
    box = next(
        c for c in manager.cis.values() if any(i.address == mac for i in c.interfaces)
    )
    assert box.area == "Woonkamer"
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (app.ci_id, "runs_on", box.ci_id) in rels


async def test_hardware_and_cloud_are_left_alone(hass: HomeAssistant) -> None:
    """A device integration or a cloud address makes no machine."""
    manager = await _setup(hass)
    tv_entry = MockConfigEntry(domain="sometv", data={"host": "192.168.1.70"})
    tv_entry.add_to_hass(hass)
    tv = dr.async_get(hass).async_get_or_create(
        config_entry_id=tv_entry.entry_id,
        identifiers={("sometv", "tv")},
        manufacturer="Acme",
        name="TV",
    )
    cloud = _program(hass, "cloudthing", "api.example.com", "Cloud")
    manager.async_rebuild()
    for device in (tv, cloud):
        ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
        assert not any(r.from_ci == ci.ci_id for r in manager.relationships)
    assert len(manager.cis) == 2
