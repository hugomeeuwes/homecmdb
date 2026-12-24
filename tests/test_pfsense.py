"""Tests for the pfSense router adapter (REST API package v2)."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.homecmdb.adapters import AdapterAuthError, AdapterError
from custom_components.homecmdb.adapters.pfsense import PfSenseAdapter
from custom_components.homecmdb.const import DOMAIN

URL = "https://192.168.1.1"
CONFIG = {"adapter": "pfsense", "url": URL, "api_key": "key", "verify_ssl": False}

ANSWERS = {
    "system/version": {"version": "2.8.1-RELEASE", "base": "2.8.1", "patch": "0"},
    "system/hostname": {"hostname": "firewall", "domain": "home.arpa"},
    "diagnostics/arp_table": [
        {
            "hostname": "?",
            "ip_address": "192.168.1.1",
            "mac_address": "aa:aa:aa:00:00:01",
            "interface": "LAN",
            "permanent": True,
            "expires": "",
        },
        {
            "hostname": "laptop",
            "ip_address": "192.168.1.20",
            "mac_address": "aa:aa:aa:00:00:02",
            "interface": "LAN",
            "permanent": False,
            "expires": "Expires in 1100 seconds",
        },
        {
            "hostname": "?",
            "ip_address": "203.0.113.1",
            "mac_address": "aa:aa:aa:00:00:09",
            "interface": "WAN",
            "permanent": False,
            "expires": "Expires in 900 seconds",
        },
    ],
    "status/dhcp_server/leases": [
        {
            "ip": "192.168.1.30",
            "mac": "AA:AA:AA:00:00:03",
            "hostname": "printer",
            "if": "lan",
            "active_status": "static",
            "online_status": "idle/offline",
        },
        {
            "ip": "192.168.1.40",
            "mac": "aa:aa:aa:00:00:04",
            "hostname": "old",
            "active_status": "expired",
            "online_status": "idle/offline",
        },
    ],
    "status/interfaces": [
        {
            "name": "wan",
            "descr": "WAN",
            "hwif": "igc0",
            "status": "up",
            "ipaddr": "203.0.113.10",
            "gateway": "203.0.113.1",
        },
        {"name": "lan", "descr": "LAN", "hwif": "igc1", "ipaddr": "192.168.1.1"},
    ],
    "status/gateways": [
        {
            "name": "WAN_DHCP",
            "monitorip": "203.0.113.1",
            "delay": 4.2,
            "loss": 0,
            "status": "online",
            "substatus": "none",
        }
    ],
}


def _mock(mock: AiohttpClientMocker, **statuses: int) -> None:
    for path, data in ANSWERS.items():
        status = statuses.get(path.rsplit("/", 1)[-1], 200)
        mock.get(f"{URL}/api/v2/{path}", status=status, json={"data": data})
    for path in ("firewall/rules", "users"):
        status = statuses.get(path.rsplit("/", 1)[-1], 403)
        mock.get(f"{URL}/api/v2/{path}", status=status, json={"data": []})


async def test_snapshot(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Identity, internet connection, ARP table and leases."""
    _mock(aioclient_mock)
    adapter = PfSenseAdapter(async_get_clientsession(hass), CONFIG)
    snap = await adapter.async_get_snapshot()
    router = snap.router
    assert (router.name, router.firmware) == ("firewall", "2.8.1-RELEASE")
    assert router.wan is not None
    assert router.wan["gateway"] == "203.0.113.1"
    assert router.wan["gateway_status"] == "online"
    clients = snap.clients
    assert clients["aa:aa:aa:00:00:01"].own
    laptop = clients["aa:aa:aa:00:00:02"]
    assert laptop.online and laptop.hostname == "laptop" and not laptop.upstream
    printer = clients["aa:aa:aa:00:00:03"]
    assert printer.static_lease and not printer.online
    assert "aa:aa:aa:00:00:04" not in clients  # expired lease
    assert clients["aa:aa:aa:00:00:09"].upstream  # the provider's gateway
    assert await adapter.async_excess_privileges() == []
    assert all(m == "GET" for m, *_ in aioclient_mock.mock_calls)
    assert all(c[3]["X-API-Key"] == "key" for c in aioclient_mock.mock_calls)


async def test_privileges(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Optional pages may be closed; too many rights are reported."""
    _mock(aioclient_mock, gateways=403, interfaces=403, hostname=403, users=200)
    adapter = PfSenseAdapter(async_get_clientsession(hass), CONFIG)
    checks = await adapter.async_check_privileges()
    assert checks["ARP table"] and checks["DHCP leases"]
    assert not checks["Host name (optional)"]
    info = await adapter.async_get_router_info()
    assert info.name == "pfSense" and info.wan is None
    assert await adapter.async_excess_privileges() == ["Users"]


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, AdapterAuthError), (403, AdapterAuthError), (404, AdapterError)],
)
async def test_errors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    status: int,
    error: type[Exception],
) -> None:
    """A wrong key, a missing right and a missing package."""
    _mock(aioclient_mock, version=status)
    adapter = PfSenseAdapter(async_get_clientsession(hass), CONFIG)
    with pytest.raises(error):
        await adapter.async_get_router_info()


async def test_options_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """pfSense has its own form; the test result comes before saving."""
    _mock(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    flow = await hass.config_entries.options.async_init(entry.entry_id)

    async def step(data: dict) -> dict:
        return await hass.config_entries.options.async_configure(flow["flow_id"], data)

    result = flow
    while result["type"] == "menu":
        options = result["menu_options"]
        result = await step(
            {"next_step_id": "router" if "router" in options else "sources"}
        )
    result = await step({"adapter": "pfsense"})
    assert result["step_id"] == "router_pfsense"
    result = await step({k: v for k, v in CONFIG.items() if k != "adapter"})
    assert result["step_id"] == "router_check"
    assert "✅ ARP table" in str(result["description_placeholders"])
