"""Tests for the OpenWrt router adapter (ubus over HTTP)."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.adapters import AdapterAuthError
from custom_components.homecmdb.adapters.openwrt import parse_arp

URL = "http://192.168.1.1"
CONFIG = {
    "adapter": "openwrt",
    "url": URL,
    "username": "homecmdb",
    "password": "secret",
    "verify_ssl": False,
}
SID = "a" * 32

ARP = (
    "IP address       HW type     Flags       HW address            Mask     Device\n"
    "192.168.1.20     0x1         0x2         aa:aa:aa:00:00:01     *        br-lan\n"
    "192.168.1.40     0x1         0x0         aa:aa:aa:00:00:03     *        br-lan\n"
    "192.168.1.99     0x1         0x0         00:00:00:00:00:00     *        br-lan\n"
)

ANSWERS = {
    ("system", "board"): {
        "hostname": "OpenWrt",
        "model": "GL.iNet GL-MT6000",
        "board_name": "glinet,gl-mt6000",
        "release": {"distribution": "OpenWrt", "version": "24.10.0"},
    },
    ("luci-rpc", "getDHCPLeases"): {
        "dhcp_leases": [
            {
                "expires": 3600,
                "hostname": "tuya-plug",
                "ipaddr": "192.168.1.30",
                "macaddr": "AA:AA:AA:00:00:02",
            },
            {
                "expires": 0,
                "hostname": "printer",
                "ipaddr": "192.168.1.40",
                "macaddr": "aa:aa:aa:00:00:03",
            },
        ],
        "dhcp6_leases": [
            {
                "hostname": "nas",
                "ip6addrs": ["2001:db8::20/128"],
                "macaddr": "aa:aa:aa:00:00:01",
            }
        ],
    },
    ("luci-rpc", "getHostHints"): {
        "AA:AA:AA:00:00:01": {"ipaddrs": ["192.168.1.20"], "name": "nas"},
    },
    ("file", "read"): {"data": ARP},
    ("iwinfo", "devices"): {"devices": ["phy0-ap0"]},
    ("iwinfo", "assoclist"): {"results": [{"mac": "AA:AA:AA:00:00:02"}]},
    ("uci", "get"): {"values": {"cfg01": {"mac": "aa:aa:aa:00:00:02", "ip": "x"}}},
}


def _mock(aioclient_mock: AiohttpClientMocker, *, root: bool = False, deny=()):
    async def answer(method, url, data):
        sid, obj, func, args = data["params"]
        if (obj, func) == ("session", "login"):
            if args["password"] != "secret":
                result = [6]
            else:
                result = [0, {"ubus_rpc_session": SID}]
        elif (obj, func) == ("session", "access"):
            result = [0, {"access": root}]
        elif sid != SID:
            return AiohttpClientMockResponse(
                method,
                url,
                json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32002}},
            )
        elif (obj, func) in deny:
            result = [6]
        elif (obj, func) in ANSWERS:
            result = [0, ANSWERS[(obj, func)]]
        else:
            result = [3]
        return AiohttpClientMockResponse(
            method, url, json={"jsonrpc": "2.0", "id": 1, "result": result}
        )

    aioclient_mock.post(f"{URL}/ubus", side_effect=answer)


def test_parse_arp() -> None:
    """Complete entries are online; the all-zero MAC is skipped."""
    rows = parse_arp(ARP)
    assert rows == [
        ("192.168.1.20", "aa:aa:aa:00:00:01", True, "br-lan"),
        ("192.168.1.40", "aa:aa:aa:00:00:03", False, "br-lan"),
    ]


async def test_openwrt_adapter(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Hosts, leases, ARP and wifi clients are merged per MAC."""
    from custom_components.homecmdb.router import create_adapter

    _mock(aioclient_mock)
    adapter = create_adapter(hass, CONFIG)
    snapshot = await adapter.async_get_snapshot()
    assert snapshot.router.model == "GL.iNet GL-MT6000"
    assert snapshot.router.firmware == "24.10.0"
    clients = snapshot.clients
    assert set(clients) == {
        "aa:aa:aa:00:00:01",
        "aa:aa:aa:00:00:02",
        "aa:aa:aa:00:00:03",
    }
    nas = clients["aa:aa:aa:00:00:01"]
    assert nas.online and nas.hostname == "nas"
    assert set(nas.ips) == {"192.168.1.20", "2001:db8::20"}
    plug = clients["aa:aa:aa:00:00:02"]
    assert plug.online and plug.static_lease and plug.hostname == "tuya-plug"
    printer = clients["aa:aa:aa:00:00:03"]
    assert not printer.online

    checks = await adapter.async_check_privileges()
    assert all(checks.values())
    assert await adapter.async_excess_privileges() == []


async def test_openwrt_privileges_and_auth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Missing calls are reported; root is flagged; a bad password fails."""
    from custom_components.homecmdb.router import create_adapter

    _mock(aioclient_mock, root=True, deny={("file", "read")})
    adapter = create_adapter(hass, CONFIG)
    checks = await adapter.async_check_privileges()
    assert checks["file read /proc/net/arp"] is False
    assert checks["system board"] is True
    assert "uci set (change settings)" in await adapter.async_excess_privileges()
    # Without the ARP table the leases and hints still come through.
    clients = await adapter.async_get_clients()
    assert "aa:aa:aa:00:00:01" in clients

    bad = create_adapter(hass, {**CONFIG, "password": "wrong"})
    try:
        await bad.async_get_router_info()
    except AdapterAuthError:
        pass
    else:
        raise AssertionError("expected AdapterAuthError")


async def test_openwrt_options_flow(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """OpenWrt has its own settings step; root is flagged before saving."""
    from homeassistant.data_entry_flow import FlowResultType
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.homecmdb.const import DOMAIN

    _mock(aioclient_mock, root=True)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "router"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"adapter": "openwrt"}
    )
    assert result["step_id"] == "router_openwrt"
    settings = {k: v for k, v in CONFIG.items() if k != "adapter"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], settings
    )
    assert result["step_id"] == "router_check"
    assert "uci set" in result["description_placeholders"]["excess"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"save_anyway": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["router"]["adapter"] == "openwrt"
    await hass.async_block_till_done()
