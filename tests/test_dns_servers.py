"""Tests for the AdGuard Home and Technitium connections."""

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.connections import create_connection_adapter
from custom_components.homecmdb.const import DOMAIN

ADGUARD_URL = "http://192.168.1.2:3000"
TECHNITIUM_URL = "http://192.168.1.3:5380"
ADGUARD = {
    "id": "ag1",
    "adapter": "adguard",
    "url": "192.168.1.2:3000",
    "username": "user",
    "password": "pw",
}
TECHNITIUM = {
    "id": "te1",
    "adapter": "technitium",
    "url": "192.168.1.3:5380",
    "token": "secret",
}


def _mock_adguard(mock: AiohttpClientMocker, *, dhcp: bool) -> None:
    future = (dt_util.utcnow() + timedelta(hours=5)).isoformat()
    past = (dt_util.utcnow() - timedelta(hours=5)).isoformat()
    mock.get(f"{ADGUARD_URL}/control/status", json={"version": "v0.107.60"})
    mock.get(
        f"{ADGUARD_URL}/control/dhcp/status",
        json={
            "enabled": dhcp,
            "leases": [
                {
                    "mac": "A8:BB:CC:00:00:01",
                    "ip": "192.168.1.50",
                    "hostname": "esp-keuken",
                    "expires": future,
                },
                {
                    "mac": "a8:bb:cc:00:00:02",
                    "ip": "192.168.1.51",
                    "hostname": "",
                    "expires": past,
                },
            ],
            "static_leases": [
                {"mac": "a8:bb:cc:00:00:03", "ip": "192.168.1.60", "hostname": "nas"}
            ],
        },
    )
    mock.get(
        f"{ADGUARD_URL}/control/clients",
        json={
            "clients": None,
            "auto_clients": [
                {"ip": "192.168.1.51", "name": "tablet", "source": "rDNS"},
                {"ip": "8.8.8.8", "name": "Example Org", "source": "WHOIS"},
                {"ip": "192.168.1.70", "name": "", "source": "ARP"},
            ],
        },
    )


async def _setup(hass: HomeAssistant, connection: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [connection]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_adguard_as_dhcp_server(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Leases become devices; a running lease counts as online."""
    _mock_adguard(aioclient_mock, dhcp=True)
    entry = await _setup(hass, ADGUARD)
    by_ip = {ip: c for c in entry.runtime_data.cis.values() for ip in c.ip_addresses}
    assert by_ip["192.168.1.50"].hostname == "esp-keuken"
    assert by_ip["192.168.1.50"].online is True
    # No name in the lease: AdGuard Home found one for the address.
    assert by_ip["192.168.1.51"].hostname == "tablet"
    assert by_ip["192.168.1.51"].online is False
    assert by_ip["192.168.1.60"].hostname == "nas"
    app = by_ip["192.168.1.2"]
    assert app.connection == "adguard" and app.ci_class == "application"
    assert app.firmware == "v0.107.60"
    sent = [c[3] for c in aioclient_mock.mock_calls]
    assert all(h["Authorization"].startswith("Basic ") for h in sent)


async def test_adguard_without_dhcp(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Without its DHCP server it adds no devices and marks none offline."""
    src = MockConfigEntry(domain="hue")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, "a8:bb:cc:00:00:09")},
        name="Bridge",
    )
    _mock_adguard(aioclient_mock, dhcp=False)
    entry = await _setup(hass, ADGUARD)
    cis = entry.runtime_data.cis.values()
    assert not any("192.168.1.50" in c.ip_addresses for c in cis)
    bridge = next(c for c in cis if c.ha_device_id == device.id)
    assert bridge.online is None


def _mock_technitium(mock: AiohttpClientMocker, rights: dict) -> None:
    mock.post(
        f"{TECHNITIUM_URL}/api/user/session/get",
        json={
            "username": "homecmdb",
            "info": {"version": "14.3", "permissions": rights},
            "status": "ok",
        },
    )
    mock.post(
        f"{TECHNITIUM_URL}/api/dhcp/leases/list",
        json={
            "response": {
                "leases": [
                    {
                        "scope": "Default",
                        "type": "Reserved",
                        "hardwareAddress": "AA-BB-CC-00-00-01",
                        "address": "192.168.1.5",
                        "hostName": "server1.local",
                        "leaseExpires": "09/26/2099 14:27:12",
                    }
                ]
            },
            "status": "ok",
        },
    )


async def test_technitium(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Leases become devices; a token that may change things is reported."""
    view = {"canView": True, "canModify": False, "canDelete": False}
    _mock_technitium(
        aioclient_mock, {"DhcpServer": view, "Zones": {**view, "canModify": True}}
    )
    entry = await _setup(hass, TECHNITIUM)
    manager = entry.runtime_data
    by_ip = {ip: c for c in manager.cis.values() for ip in c.ip_addresses}
    assert by_ip["192.168.1.5"].hostname == "server1.local"
    assert by_ip["192.168.1.5"].online is True
    assert by_ip["192.168.1.3"].firmware == "14.3"
    assert manager.connections["te1"].data.excess_privileges == ["Zones"]
    # The token goes in the body, never in the address.
    assert all("secret" not in str(c[1]) for c in aioclient_mock.mock_calls)


async def test_technitium_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A wrong token and a missing right each say what is wrong."""
    adapter = create_connection_adapter(hass, TECHNITIUM)
    _mock_technitium(aioclient_mock, {"DhcpServer": {"canView": False}})
    with pytest.raises(AdapterError, match="may not view the DHCP server"):
        await adapter.async_get_data()
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"{TECHNITIUM_URL}/api/user/session/get", json={"status": "invalid-token"}
    )
    with pytest.raises(AdapterAuthError):
        await adapter.async_get_data()


async def test_adguard_wrong_password(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A rejected login is an auth error."""
    aioclient_mock.get(f"{ADGUARD_URL}/control/status", status=401)
    with pytest.raises(AdapterAuthError):
        await create_connection_adapter(hass, ADGUARD).async_get_data()
