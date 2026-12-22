"""Tests for deleting items that are gone from HA and the network."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN

MAC = "aa:aa:aa:00:00:01"


async def _setup(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _device(hass: HomeAssistant, uid: str, **kwargs) -> dr.DeviceEntry:
    src = MockConfigEntry(domain="demo_source")
    src.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("demo_source", uid)},
        name=uid,
        **kwargs,
    )


def _snapshot(*clients: NetworkClient) -> NetworkSnapshot:
    return NetworkSnapshot(
        router=RouterInfo(name="router"), clients={c.mac: c for c in clients}
    )


def _id(manager, name: str) -> str:
    return next(c.ci_id for c in manager.cis.values() if c.name == name)


async def test_remove_gone_ha_device(hass: HomeAssistant, hass_ws_client) -> None:
    """A device removed from HA can be deleted, with what was entered for it."""
    kodi, tv = _device(hass, "Kodi"), _device(hass, "TV")
    manager = await _setup(hass)
    kodi_id, tv_id = _id(manager, "Kodi"), _id(manager, "TV")
    manager.async_add_relation(kodi_id, "runs_on", tv_id)
    manager.async_set_overrides(kodi_id, {"area": "Zolder"})
    client = await hass_ws_client(hass)

    # Still in HA: refused, nothing changes.
    await client.send_json_auto_id({"type": f"{DOMAIN}/remove_gone", "ci_id": kodi_id})
    assert not (await client.receive_json())["success"]
    assert kodi_id in manager.cis

    dr.async_get(hass).async_remove_device(kodi.id)
    manager.async_rebuild()
    assert manager.cis[kodi_id].removable
    assert not manager.cis[tv_id].removable

    await client.send_json_auto_id({"type": f"{DOMAIN}/remove_gone", "ci_id": kodi_id})
    assert (await client.receive_json())["success"]
    manager.async_rebuild()
    assert kodi_id not in manager.cis
    stored = manager._data_to_save()
    assert kodi_id not in stored["records"]
    assert stored["relations"] == []
    assert tv_id in manager.cis
    assert dr.async_get(hass).async_get(tv.id)


async def test_remove_gone_merged(hass: HomeAssistant) -> None:
    """Merged devices that are all gone leave no records or links behind."""
    one, two = _device(hass, "One"), _device(hass, "Two")
    manager = await _setup(hass)
    merged = manager.async_merge([_id(manager, "One"), _id(manager, "Two")])
    dr.async_get(hass).async_remove_device(one.id)
    manager.async_rebuild()
    assert not manager.cis[merged].removable
    dr.async_get(hass).async_remove_device(two.id)
    manager.async_rebuild()
    manager.async_remove_gone(merged)
    stored = manager._data_to_save()
    assert not manager.cis
    assert not stored["records"]
    assert not stored["links"]


async def test_network_only_and_seen_again(hass: HomeAssistant) -> None:
    """Only a device the router no longer lists can be deleted."""
    manager = await _setup(hass)
    client = NetworkClient(mac=MAC, ips=["192.168.1.20"], online=False)
    manager.network = _snapshot(client)
    manager.async_rebuild()
    ci_id = _id(manager, MAC)
    # Offline, but still listed (a lease): it would come straight back.
    assert not manager.cis[ci_id].removable
    with pytest.raises(ValueError):
        manager.async_remove_gone(ci_id)

    manager.network = _snapshot()
    manager.async_rebuild()
    assert manager.cis[ci_id].removable
    # Back on the network since the last rebuild: refused.
    manager.network = _snapshot(client)
    with pytest.raises(ValueError):
        manager.async_remove_gone(ci_id)

    manager.network = _snapshot()
    manager.async_remove_gone(ci_id)
    assert ci_id not in manager.cis
    # The router itself is never removable.
    assert not manager.cis[_id(manager, "router")].removable


async def test_gone_from_ha_but_on_network(hass: HomeAssistant) -> None:
    """A device that left HA but is still on the network stays."""
    device = _device(hass, "Plug", connections={(dr.CONNECTION_NETWORK_MAC, MAC)})
    manager = await _setup(hass)
    ci_id = _id(manager, "Plug")
    manager.network = _snapshot(NetworkClient(mac=MAC, online=True))
    dr.async_get(hass).async_remove_device(device.id)
    manager.async_rebuild()
    assert not manager.cis[ci_id].removable
