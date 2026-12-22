"""Tests for the running / stopped state of virtual machines and containers."""

from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.models import ConfigurationItem
from custom_components.homecmdb.run_state import set_run_state
from custom_components.homecmdb.vm_fold import absorb

from .test_connections import PROXMOX, PVE, _mock_proxmox


def _ci(**kw) -> ConfigurationItem:
    return ConfigurationItem(
        ci_id="x", name="x", ci_class="virtual_machine", first_seen="x", **kw
    )


def _guest(hass: HomeAssistant, name: str, states: dict[str, tuple[str, dict]]) -> str:
    """A VM device of the Proxmox VE integration with its status entities."""
    entry = next(iter(hass.config_entries.async_entries("proxmoxve")), None)
    if entry is None:
        entry = MockConfigEntry(domain="proxmoxve", data={"host": "192.168.100.2"})
        entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("proxmoxve", f"{entry.entry_id}_vm_{name}")},
        name=name,
    )
    for domain, (state, attrs) in states.items():
        entity = er.async_get(hass).async_get_or_create(
            domain,
            "proxmoxve",
            f"{name}_{domain}",
            suggested_object_id=f"{name}_status",
            device_id=device.id,
        )
        hass.states.async_set(entity.entity_id, state, attrs)
    return device.id


async def _setup(hass: HomeAssistant, options: dict):
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _by_device(inv, device_id: str) -> ConfigurationItem:
    return next(c for c in inv.cis.values() if device_id in c.ha_device_ids)


def test_set_run_state() -> None:
    """Not running is offline; running only fills in an unknown status."""
    ci = _ci(online=True)
    set_run_state(ci, "exited")
    assert (ci.run_state, ci.online) == ("exited", False)
    ci = _ci()
    set_run_state(ci, "running")
    assert ci.online is True
    ci = _ci(online=False)
    set_run_state(ci, "running")
    assert (ci.run_state, ci.online) == ("running", False)
    set_run_state(ci, None)
    assert ci.run_state == "running"


def test_folded_vm_passes_its_state_on() -> None:
    """The system in a stopped VM is off, whatever the ARP table still says."""
    system = _ci(online=True)
    absorb(system, _ci(run_state="stopped", online=False))
    assert (system.run_state, system.online) == ("stopped", False)


async def test_state_from_home_assistant(hass: HomeAssistant) -> None:
    """Without a connection the integration's entities tell the state."""
    running = {"device_class": "running"}
    off = _guest(
        hass, "off", {"binary_sensor": ("off", running), "sensor": ("stopped", {})}
    )
    on = _guest(hass, "on", {"binary_sensor": ("on", running)})
    paused = _guest(
        hass, "paused", {"binary_sensor": ("off", running), "sensor": ("paused", {})}
    )
    gone = _guest(hass, "gone", {"binary_sensor": ("unavailable", running)})
    inv = await _setup(hass, {})
    got = {
        k: (_by_device(inv, d).run_state, _by_device(inv, d).online)
        for k, d in {"off": off, "on": on, "paused": paused, "gone": gone}.items()
    }
    assert got == {
        "off": ("stopped", False),
        "on": ("running", True),
        "paused": ("paused", False),
        "gone": (None, None),
    }
    # A machine that is off (on purpose) is no problem.
    found = inv.problems._check_offline(inv.cis, dt_util.utcnow() + timedelta(days=2))
    assert _by_device(inv, off).last_seen
    assert _by_device(inv, off).ci_id not in {c for p in found for c in p.ci_ids}

    # Started since: seen at the next tick, also without a router.
    hass.states.async_set("binary_sensor.off_status", "on", running)
    hass.states.async_set("sensor.off_status", "running")
    inv._on_wifi_tick(None)
    await inv._async_rebuild_and_notify()
    assert _by_device(inv, off).run_state == "running"
    assert _by_device(inv, off).online is True


async def test_state_from_proxmox_connection(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A VM that Home Assistant knows too gets the state of the connection."""
    device_id = _guest(hass, "desk", {})
    aioclient_mock.get(
        f"{PVE}/cluster/resources?type=vm",
        json={
            "data": [
                {"vmid": i, "name": n, "node": "pve", "type": "qemu", "status": s}
                for i, n, s in (
                    (110, "desk", "stopped"),
                    (111, "other", "running"),
                    (112, "lost", "unknown"),
                )
            ]
        },
    )
    for vmid in (110, 111, 112):
        aioclient_mock.get(f"{PVE}/nodes/pve/qemu/{vmid}/config", json={"data": {}})
    _mock_proxmox(aioclient_mock)
    inv = await _setup(hass, {"connections": [PROXMOX]})
    desk = _by_device(inv, device_id)
    assert (desk.run_state, desk.online) == ("stopped", False)
    by_name = {c.name: c for c in inv.cis.values()}
    assert by_name["other"].run_state == "running" and by_name["other"].online
    assert by_name["lost"].run_state is None
