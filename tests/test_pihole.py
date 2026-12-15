"""Tests for the Pi-hole connection (network table, IPv6)."""

import time

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.adapters.pihole import parse_devices
from custom_components.homecmdb.const import DOMAIN

URL = "http://192.168.1.2"
PIHOLE = {"id": "ph1", "adapter": "pihole", "url": "192.168.1.2", "password": "pw"}


def _devices(now: float) -> dict:
    return {
        "devices": [
            {
                "hwaddr": "AA:BB:CC:00:00:01",
                "macVendor": "Espressif Inc.",
                "interface": "eth0",
                "ips": [
                    {"ip": "192.168.1.50", "name": "esp-keuken", "lastSeen": now - 60},
                    {"ip": "2001:db8::50", "name": None, "lastSeen": now - 120},
                ],
            },
            # Old address: left out. Device without MAC: skipped.
            {
                "hwaddr": "aa:bb:cc:00:00:02",
                "ips": [{"ip": "192.168.1.51", "lastSeen": now - 30 * 86400}],
            },
            {"hwaddr": "ip-192.168.1.99", "ips": [{"ip": "192.168.1.99"}]},
        ]
    }


def test_parse_devices() -> None:
    """MACs, IPv4 and IPv6 addresses and recency come from the network table."""
    now = time.time()
    clients = parse_devices(_devices(now), now)
    assert set(clients) == {"aa:bb:cc:00:00:01"}
    esp = clients["aa:bb:cc:00:00:01"]
    assert esp.ips == ["192.168.1.50", "2001:db8::50"]
    assert esp.hostname == "esp-keuken" and esp.vendor == "Espressif Inc."
    assert esp.online and esp.seen_in == ["dns"]


async def test_pihole_without_router(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without a router, Pi-hole devices become network items; session closed."""
    aioclient_mock.post(
        f"{URL}/api/auth", json={"session": {"valid": True, "sid": "abc"}}
    )
    aioclient_mock.get(f"{URL}/api/network/devices", json=_devices(time.time()))
    aioclient_mock.get(
        f"{URL}/api/info/version",
        json={"version": {"core": {"local": {"version": "v6.1"}}}},
    )
    aioclient_mock.delete(f"{URL}/api/auth", status=204)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [PIHOLE]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    cis = entry.runtime_data.cis
    ci = next(c for c in cis.values() if c.hostname == "esp-keuken")
    # The Pi-hole itself: an application at the connection's address.
    app = next(c for c in cis.values() if c.connection == "pihole")
    assert app.ci_class == "application" and app.ip_addresses == ["192.168.1.2"]
    assert app.firmware == "v6.1"
    assert ci.ip_addresses == ["192.168.1.50", "2001:db8::50"]
    assert ci.online is True
    calls = [(m, str(u)) for m, u, *_ in aioclient_mock.mock_calls]
    assert ("DELETE", f"{URL}/api/auth") in calls
    headers = [c[3] for c in aioclient_mock.mock_calls if "devices" in str(c[1])]
    assert headers[0]["X-FTL-SID"] == "abc"


async def test_pihole_wrong_password(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A rejected password is an auth error, not a crash."""
    import pytest

    from custom_components.homecmdb.adapters import AdapterAuthError
    from custom_components.homecmdb.connections import create_connection_adapter

    aioclient_mock.post(
        f"{URL}/api/auth",
        status=401,
        json={"session": {"valid": False, "message": "password incorrect"}},
    )
    with pytest.raises(AdapterAuthError):
        await create_connection_adapter(hass, PIHOLE).async_get_data()


async def test_pihole_ha_device_gets_address(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The Pi-hole device of its HA integration gets the connection's IP."""
    from homeassistant.helpers import device_registry as dr

    src = MockConfigEntry(domain="pi_hole")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("pi_hole", "ph")},
        name="Pi-hole",
        configuration_url=f"{URL}/admin",
    )
    aioclient_mock.post(
        f"{URL}/api/auth", json={"session": {"valid": True, "sid": None}}
    )
    aioclient_mock.get(f"{URL}/api/network/devices", json={"devices": []})
    aioclient_mock.get(f"{URL}/api/info/version", json={})
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [PIHOLE]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    app = next(
        c for c in entry.runtime_data.cis.values() if c.ha_device_id == device.id
    )
    assert app.ip_addresses == ["192.168.1.2"]
    assert app.connection == "pihole"
    assert sum(1 for c in entry.runtime_data.cis.values() if c.connection) == 1
