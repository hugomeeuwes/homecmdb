"""Tests for the router adapter interface, the OPNsense adapter and merging."""

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
    normalize_mac,
)
from custom_components.homecmdb.const import DOMAIN

URL = "https://192.168.1.1"
ROUTER = {
    "adapter": "opnsense",
    "url": URL,
    "api_key": "key",
    "api_secret": "secret",
    "verify_ssl": False,
}

SYSTEM_INFO = {
    "name": "fw.home.arpa",
    "versions": ["OPNsense 25.7.9-amd64", "FreeBSD 14.3-RELEASE-p5"],
}
ARP = {
    "rows": [
        {
            "mac": "AA:AA:AA:00:00:01",
            "ip": "192.168.1.20",
            "intf": "igb1",
            "intf_description": "LAN",
            "hostname": "nas.home.arpa",
            "manufacturer": "Synology",
            "expired": False,
        },
        {
            "mac": "aa:aa:aa:00:00:02",
            "ip": "192.168.1.30",
            "intf_description": "LAN",
            "hostname": "",
            "manufacturer": "Espressif",
            "expired": False,
        },
    ],
    "total": 2,
}
KEA = {
    "rows": [
        {
            "address": "192.168.1.40",
            "hwaddr": "aa:aa:aa:00:00:03",
            "hostname": "printer",
            "if_descr": "LAN",
        },
        {
            "address": "192.168.1.30",
            "hwaddr": "aa:aa:aa:00:00:02",
            "hostname": "tuya-plug",
            "if_descr": "LAN",
            "is_reserved": "1",
        },
    ]
}


def _mock_opnsense(aioclient_mock: AiohttpClientMocker, read_only: bool = True) -> None:
    # Pages HomeCMDB does not need: closed for a read-only user.
    for path in (
        "/api/firewall/filter/search_rule",
        "/api/firewall/filter/searchRule",
        "/api/core/system/status",
    ):
        if read_only:
            aioclient_mock.get(f"{URL}{path}", status=403)
        else:
            aioclient_mock.get(f"{URL}{path}", json={"rows": []})
    aioclient_mock.get(
        f"{URL}/api/diagnostics/system/system_information", json=SYSTEM_INFO
    )
    aioclient_mock.get(f"{URL}/api/diagnostics/interface/search_arp", json=ARP)
    aioclient_mock.get(
        f"{URL}/api/diagnostics/interface/search_ndp",
        json={
            "rows": [
                {"mac": "aa:aa:aa:00:00:01", "ip": "fe80::1%igb1", "intf": "igb1"},
                {"mac": "aa:aa:aa:00:00:01", "ip": "2001:db8::20", "intf": "igb1"},
            ]
        },
    )
    # Old-style ISC and dnsmasq are not installed on this router.
    aioclient_mock.get(f"{URL}/api/dhcpv4/leases/search_lease", status=404)
    aioclient_mock.get(f"{URL}/api/dhcpv4/leases/searchLease", status=404)
    aioclient_mock.get(f"{URL}/api/dnsmasq/leases/search", status=403)
    aioclient_mock.get(f"{URL}/api/kea/leases4/search", json=KEA)
    # A name entered in Unbound beats the name the device gave DHCP.
    aioclient_mock.get(
        f"{URL}/api/unbound/settings/search_host_override",
        json={
            "rows": [
                {
                    "enabled": "1",
                    "hostname": "printer",
                    "domain": "lan",
                    "rr": "A (IPv4 address)",
                    "server": "192.168.1.40",
                },
                {"enabled": "1", "hostname": "*", "rr": "A", "server": "192.168.1.20"},
                {
                    "enabled": "0",
                    "hostname": "old",
                    "rr": "A",
                    "server": "192.168.1.30",
                },
                {
                    "enabled": "1",
                    "hostname": "mail",
                    "rr": "MX (Mail server)",
                    "server": "",
                },
            ]
        },
    )
    aioclient_mock.get(
        f"{URL}/api/interfaces/overview/interfaces_info",
        json={
            "rows": [
                {"identifier": "lan", "status": "up", "addr4": "192.168.1.1/24"},
                {
                    "identifier": "wan",
                    "description": "WAN",
                    "status": "up",
                    "addr4": "203.0.113.7/24",
                    "gateways": ["203.0.113.1"],
                },
            ]
        },
    )
    aioclient_mock.get(
        f"{URL}/api/routes/gateway/status",
        json={
            "items": [
                {
                    "name": "WAN_DHCP",
                    "address": "203.0.113.1",
                    "status": "loss",
                    "delay": "5.2 ms",
                    "loss": "12.0 %",
                }
            ],
            "status": "ok",
        },
    )
    for path in (
        "/api/dnsmasq/settings/search_host",
        "/api/dnsmasq/settings/searchHost",
    ):
        aioclient_mock.get(f"{URL}{path}", status=403)


def test_normalize_mac() -> None:
    """MACs in any notation become lower-case colon form."""
    assert normalize_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aabb.ccdd.eeff") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("(incomplete)") is None
    assert normalize_mac(None) is None


async def test_opnsense_adapter(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """ARP and leases from whichever DHCP server exists are merged per MAC."""
    from custom_components.homecmdb.router import create_adapter

    _mock_opnsense(aioclient_mock)
    snapshot = await create_adapter(hass, ROUTER).async_get_snapshot()

    assert snapshot.router.name == "fw.home.arpa"
    assert snapshot.router.firmware == "25.7.9"
    assert snapshot.router.wan == {
        "interface": "WAN",
        "status": "up",
        "ipv4": "203.0.113.7",
        "gateway": "203.0.113.1",
        "gateway_status": "loss",
        "delay_ms": 5.2,
        "loss_pct": 12.0,
    }
    clients = snapshot.clients
    assert set(clients) == {
        "aa:aa:aa:00:00:01",
        "aa:aa:aa:00:00:02",
        "aa:aa:aa:00:00:03",
    }
    nas = clients["aa:aa:aa:00:00:01"]
    assert nas.online and nas.vendor == "Synology"
    assert nas.ips == ["192.168.1.20", "fe80::1", "2001:db8::20"]
    assert nas.active_ips == ["192.168.1.20"]  # IPv6 neighbours: addresses only
    plug = clients["aa:aa:aa:00:00:02"]
    assert plug.hostname == "tuya-plug"
    assert plug.static_lease and plug.seen_in == ["arp", "dhcp"]
    printer = clients["aa:aa:aa:00:00:03"]
    assert not printer.online and printer.ips == ["192.168.1.40"]
    assert printer.hostname == "printer"


async def test_opnsense_auth_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A rejected key is reported as an auth error in the options flow."""
    aioclient_mock.get(f"{URL}/api/diagnostics/system/system_information", status=401)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "router"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"adapter": "opnsense"}
    )
    assert result["step_id"] == "router_settings"
    settings = {k: v for k, v in ROUTER.items() if k != "adapter"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], settings
    )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_router_options_and_merge(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_storage
) -> None:
    """Configuring OPNsense enriches HA devices and adds unknown devices."""
    _mock_opnsense(aioclient_mock)
    dev_reg = dr.async_get(hass)
    syn = MockConfigEntry(domain="synology_dsm")
    syn.add_to_hass(hass)
    nas = dev_reg.async_get_or_create(
        config_entry_id=syn.entry_id,
        identifiers={("synology_dsm", "nas")},
        connections={(dr.CONNECTION_NETWORK_MAC, "aa:aa:aa:00:00:01")},
        name="NAS",
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "router"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"adapter": "opnsense"}
    )
    settings = {k: v for k, v in ROUTER.items() if k != "adapter"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], settings
    )
    # The privilege test is always shown; all needed rights work.
    assert result["step_id"] == "router_check"
    assert "✅ Diagnostics: ARP Table" in result["description_placeholders"]["checks"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"save_anyway": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["router"] == ROUTER
    await hass.async_block_till_done()  # entry reloads with the router

    manager = entry.runtime_data
    router_ci = manager.cis[manager.router_ci_id]
    assert router_ci.wan["ipv4"] == "203.0.113.7"
    manager.problems.async_evaluate()
    wan = manager.problems.problems[f"internet_down:{router_ci.ci_id}"]
    assert wan.severity == "warning"
    assert wan.details["name"] == "WAN, link up, gateway loss, 12% loss"
    assert manager.router is not None
    cis = list(manager.cis.values())
    by_mac = {i.address: c for c in cis for i in c.interfaces if i.kind == "mac"}

    nas_ci = by_mac["aa:aa:aa:00:00:01"]
    assert nas_ci.ha_device_id == nas.id
    # IPv4 first, then global IPv6, link-local last.
    assert nas_ci.ip_addresses == ["192.168.1.20", "2001:db8::20", "fe80::1"]
    assert nas_ci.online is True and nas_ci.last_seen

    plug_ci = by_mac["aa:aa:aa:00:00:02"]
    assert plug_ci.ha_device_id is None
    # Classified from its hostname, a generic guess.
    assert plug_ci.ci_class == "iot_device"
    assert plug_ci.class_reason == "hostname"
    assert plug_ci.sources["ci_class"] == "guess"
    assert plug_ci.name == "tuya-plug"
    assert plug_ci.manufacturer == "Espressif"
    assert plug_ci.present_in_network

    router_ci = next(c for c in cis if c.model == "OPNsense")
    assert router_ci.firmware == "25.7.9"
    rels = {(r.from_ci, r.to_ci) for r in manager.relationships}
    assert (plug_ci.ci_id, router_ci.ci_id) in rels
    assert (nas_ci.ci_id, router_ci.ci_id) in rels

    # 1 HA device + router + 2 network-only devices
    assert hass.states.get("sensor.homecmdb_configuration_items").state == "4"

    # Network-only devices survive a restart, also when the router is down.
    plug_id = plug_ci.ci_id
    manager.async_set_override(plug_id, "name", "Stekker keuken")
    with patch(
        "custom_components.homecmdb.router.RouterCoordinator._async_update_data",
        side_effect=__import__(
            "homeassistant.helpers.update_coordinator", fromlist=["UpdateFailed"]
        ).UpdateFailed("down"),
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    kept = entry.runtime_data.cis[plug_id]
    assert kept.name == "Stekker keuken"
    assert kept.online is None  # unknown: no router data yet
    assert hass_storage["homecmdb.inventory"]["data"]["records"][plug_id]["mac"] == (
        "aa:aa:aa:00:00:02"
    )


async def test_ha_device_takes_over_network_only_device(hass: HomeAssistant) -> None:
    """When HA learns a MAC the router found earlier, the CIs are merged."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data

    mac = "aa:aa:aa:00:00:09"
    snapshot = NetworkSnapshot(
        router=RouterInfo(name="router"),
        clients={mac: NetworkClient(mac=mac, ips=["192.168.1.9"], online=True)},
    )
    manager.async_set_network(snapshot)
    found = next(
        c for c in manager.cis.values() if c.hostname is None and c.ip_addresses
    )
    manager.async_set_override(found.ci_id, "area", "Zolder")

    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        name="ESP",
    )
    manager.async_rebuild()
    assert found.ci_id not in manager.cis
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    assert ci.area == "Zolder"
    assert ci.ip_addresses == ["192.168.1.9"]
    assert ci.first_seen == found.first_seen


async def test_manual_schedule_and_scan_now(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_ws_client
) -> None:
    """With 'manually' nothing polls by itself; 'Scan now' polls the router."""
    _mock_opnsense(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, options={"router": ROUTER})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.router.update_interval.total_seconds() == 300

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "schedule"}
    )
    assert result["step_id"] == "schedule"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"discovery_interval": "0", "check_interval": "86400"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["discovery_interval"] == 0
    assert entry.options["router"] == ROUTER  # other options are kept
    await hass.async_block_till_done()  # entry reloads

    manager = entry.runtime_data
    assert manager.router.update_interval is None
    calls = aioclient_mock.call_count
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/scan"})
    msg = await client.receive_json()
    assert msg["success"]
    assert msg["result"] == {"router_ok": True}
    assert aioclient_mock.call_count > calls


async def test_router_is_its_ha_device(hass: HomeAssistant) -> None:
    """The router's own HA device (same web address) is the router CI."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    info = RouterInfo(name="fw.lan", firmware="25.7", configuration_url=URL)
    client = NetworkClient(mac="aa:aa:aa:00:00:09", ips=["192.168.1.9"], online=True)
    manager.async_set_network(
        NetworkSnapshot(router=info, clients={client.mac: client})
    )
    old = next(c for c in manager.cis.values() if c.name == "fw.lan")
    manager.async_set_override(old.ci_id, "area", "Meterkast")

    src = MockConfigEntry(domain="opnsense")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("opnsense", "fw")},
        name="Firewall",
        configuration_url=f"{URL}/",
    )
    manager.async_rebuild()
    assert old.ci_id not in manager.cis
    router = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    assert router.present_in_network and router.online
    assert router.firmware == "25.7"
    manager.async_rebuild()  # the next rebuild carries edits and history over
    router = manager.cis[router.ci_id]
    assert router.area == "Meterkast" and router.first_seen == old.first_seen
    rels = {(r.from_ci, r.to_ci) for r in manager.relationships}
    client_ci = next(c for c in manager.cis.values() if "192.168.1.9" in c.ip_addresses)
    assert (client_ci.ci_id, router.ci_id) in rels


async def test_second_network_card_is_part_of_machine(hass: HomeAssistant) -> None:
    """ "box" and "box-wifi" with MACs one apart: the card is part of the box."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    clients = [
        NetworkClient(
            "02:00:00:00:00:10", ["192.168.1.5"], hostname="box", online=True
        ),
        NetworkClient(
            "02:00:00:00:00:11", ["192.168.1.6"], hostname="box-wifi", online=True
        ),
        NetworkClient(
            "02:00:00:00:00:12", ["192.168.1.7"], hostname="other", online=True
        ),
    ]
    manager.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="r"), clients={c.mac: c for c in clients}
        )
    )
    by_host = {c.hostname: c.ci_id for c in manager.cis.values() if c.hostname}
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (by_host["box-wifi"], "part_of", by_host["box"]) in rels
    assert not any(
        f == by_host["other"] and t == "part_of"
        for f, t, _ in [(r[0], r[1], r[2]) for r in rels]
    )


async def test_root_key_gives_advice(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A key that can read more than needed is reported with advice."""
    _mock_opnsense(aioclient_mock, read_only=False)
    entry = MockConfigEntry(domain=DOMAIN, options={"router": ROUTER})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    assert manager.router.excess_privileges == ["Firewall: Rules", "System: Status"]
    problems = [
        p for p in manager.problems.problems.values() if p.rule == "router_privileges"
    ]
    assert len(problems) == 1
    assert problems[0].ci_ids == [manager.router_ci_id]
    assert problems[0].details["adapter"] == "opnsense"


async def test_subnet_and_router_interface(hass: HomeAssistant) -> None:
    """CIs know their subnet (configured or /24) and router interface (VLAN)."""
    entry = MockConfigEntry(domain=DOMAIN, options={"ipam_subnets": "10.0.0.0/23"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data

    snapshot = NetworkSnapshot(
        router=RouterInfo(name="router"),
        clients={
            "aa:aa:aa:00:00:01": NetworkClient(
                mac="aa:aa:aa:00:00:01",
                ips=["192.168.20.7"],
                interface="IOT",
                online=True,
            ),
            "aa:aa:aa:00:00:02": NetworkClient(
                mac="aa:aa:aa:00:00:02", ips=["10.0.1.4"], interface="LAN", online=True
            ),
        },
    )
    manager.async_set_network(snapshot)
    by_ip = {c.ip_addresses[0]: c for c in manager.cis.values() if c.ip_addresses}
    assert by_ip["192.168.20.7"].subnet == "192.168.20.0/24"
    assert by_ip["192.168.20.7"].network_segment == "IOT"
    assert by_ip["10.0.1.4"].subnet == "10.0.0.0/23"
    assert by_ip["10.0.1.4"].network_segment == "LAN"


def test_dns_names() -> None:
    """Host overrides of Unbound and dnsmasq give names per address."""
    from custom_components.homecmdb.adapters.opnsense import dns_names

    names = dns_names(
        [{"enabled": "1", "hostname": "nas", "rr": "AAAA", "server": "2001:db8::5"}],
        [
            {"host": "tv", "ip": "192.168.1.8,192.168.1.9"},
            {"host": "", "ip": "1.2.3.4"},
        ],
    )
    assert names == {"2001:db8::5": "nas", "192.168.1.8": "tv", "192.168.1.9": "tv"}
