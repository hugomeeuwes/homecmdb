"""Tests for connections (Proxmox VE API, Easy Smart switch), router
interfaces, passthrough NICs, connection suggestions and the privilege test."""

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.adapters.easy_smart import (
    parse_ports,
    parse_system_info,
)
from custom_components.homecmdb.adapters.proxmox_api import guest_macs, pci_ids
from custom_components.homecmdb.const import DOMAIN

ROUTER_URL = "https://192.168.1.1"
ROUTER = {
    "adapter": "opnsense",
    "url": ROUTER_URL,
    "api_key": "key",
    "api_secret": "secret",
    "verify_ssl": False,
}
PVE = "https://192.168.100.2:8006/api2/json"
PROXMOX = {
    "id": "pve1",
    "adapter": "proxmox",
    "url": "192.168.100.2",
    "token_id": "homecmdb@pve!homecmdb",
    "token_secret": "secret",
    "verify_ssl": False,
}
SWITCH_URL = "http://192.168.1.30"
SWITCH = {
    "id": "sw1",
    "adapter": "tplink_easy_smart",
    "url": "192.168.1.30",
    "username": "admin",
    "password": "pw",
}

PORT_PAGE = """<script>
var max_port_num = 8;
var port_middle_num  = 16;
var all_info = {
state:[1,1,1,1,1,1,1,0,0,0],
link_status:[6,0,5,0,0,0,0,0,0,0],
pkts:[1,0,2,0,0,0,0,0,0,0,0,0]
};
</script>"""
INFO_PAGE = """<script>
var info_ds = {
descriStr:[
"TL-SG108E"
],
macStr:[
"50:91:E3:00:00:01"
],
ipStr:[
"192.168.1.30"
],
firmwareStr:[
"1.0.0 Build 20230218 Rel.50633"
],
hardwareStr:[
"TL-SG108E 6.0"
]
};
</script>"""

ARP = {
    "rows": [
        # The router's own LAN port (permanent entry).
        {"mac": "00:11:22:33:44:50", "ip": "192.168.1.1", "permanent": True},
        # Its WAN port: next MAC, no lease, not marked: still the router.
        {"mac": "00:11:22:33:44:51", "ip": "10.0.0.64", "expired": False},
        # A VM's virtual network card.
        {
            "mac": "bc:24:11:00:00:01",
            "ip": "192.168.1.20",
            "hostname": "nas-a",
            "expired": False,
        },
        # The Proxmox host itself.
        {"mac": "aa:bb:cc:00:00:02", "ip": "192.168.100.2", "hostname": "pve"},
        # A switch.
        {
            "mac": "50:91:e3:00:00:01",
            "ip": "192.168.1.30",
            "hostname": "TL-SG108E",
            "expired": False,
        },
    ]
}


def _mock_router(aioclient_mock: AiohttpClientMocker, updates: bool = False) -> None:
    for path in (
        "/api/firewall/filter/search_rule",
        "/api/firewall/filter/searchRule",
        "/api/core/system/status",
        "/api/dhcpv4/leases/search_lease",
        "/api/dhcpv4/leases/searchLease",
        "/api/dnsmasq/leases/search",
        "/api/unbound/settings/search_host_override",
        "/api/unbound/settings/searchHostOverride",
        "/api/dnsmasq/settings/search_host",
        "/api/dnsmasq/settings/searchHost",
        "/api/interfaces/overview/interfaces_info",
        "/api/interfaces/overview/interfacesInfo",
        "/api/routes/gateway/status",
    ):
        aioclient_mock.get(f"{ROUTER_URL}{path}", status=404)
    aioclient_mock.get(
        f"{ROUTER_URL}/api/diagnostics/system/system_information",
        json={
            "name": "fw-a.home.arpa",
            "versions": ["OPNsense 25.7.9-amd64"],
            "updates": "Click to view pending updates."
            if updates
            else "Click to check for updates.",
        },
    )
    aioclient_mock.get(f"{ROUTER_URL}/api/diagnostics/interface/search_arp", json=ARP)
    aioclient_mock.get(f"{ROUTER_URL}/api/diagnostics/interface/search_ndp", status=404)
    aioclient_mock.get(f"{ROUTER_URL}/api/diagnostics/interface/searchNdp", status=404)
    aioclient_mock.get(f"{ROUTER_URL}/api/kea/leases4/search", json={"rows": []})


def _mock_proxmox(aioclient_mock: AiohttpClientMocker) -> None:
    def get(path: str, data) -> None:
        aioclient_mock.get(f"{PVE}{path}", json={"data": data})

    get("/version", {"version": "8.4.1", "release": "8.4"})
    get("/nodes", [{"node": "pve", "status": "online"}])
    get(
        "/nodes/pve/network",
        [
            {
                "iface": "vmbr0",
                "type": "bridge",
                "address": "192.168.100.2",
                "bridge_ports": "eno1",
                "active": 1,
            },
            {"iface": "eno1", "type": "eth", "active": 1},
        ],
    )
    get(
        "/cluster/resources?type=vm",
        [
            {
                "vmid": 100,
                "name": "fw-a",
                "node": "pve",
                "type": "qemu",
                "status": "running",
            },
            {
                "vmid": 101,
                "name": "store",
                "node": "pve",
                "type": "qemu",
                "status": "running",
            },
            {"vmid": 102, "name": "tpl", "node": "pve", "type": "qemu", "template": 1},
        ],
    )
    get("/nodes/pve/qemu/100/config", {"hostpci0": "0000:01:00,pcie=1"})
    get(
        "/nodes/pve/qemu/101/config",
        {"net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0,firewall=1"},
    )
    get(
        "/nodes/pve/hardware/pci",
        [
            {
                "id": "0000:01:00.0",
                "class": "0x020000",
                "vendor_name": "Intel Corporation",
                "device_name": "I350 Gigabit",
            },
            {
                "id": "0000:01:00.1",
                "class": "0x020000",
                "vendor_name": "Intel Corporation",
                "device_name": "I350 Gigabit",
            },
            {"id": "0000:00:02.0", "class": "0x030000", "device_name": "GPU"},
        ],
    )
    get(
        "/access/permissions",
        {"/": {"Sys.Audit": 1, "VM.Audit": 1, "VM.PowerMgmt": 1}},
    )
    get(
        "/nodes/pve/disks/list",
        [
            {
                "devpath": "/dev/nvme0n1",
                "model": "Samsung SSD 980 1TB",
                "serial": "S64ANS0T1",
                "size": 1000204886016,
                "health": "PASSED",
                "wearout": 7,
                "type": "nvme",
            },
            {
                "devpath": "/dev/sda",
                "model": "WDC WD40EFRX",
                "serial": "WD-1",
                "health": "FAILED",
                "wearout": "N/A",
                "type": "hdd",
            },
        ],
    )
    get(
        "/nodes/pve/apt/update",
        [
            {"Package": "pve-manager", "OldVersion": "8.4.1", "Version": "8.4.5"},
            {"Package": "openssl", "OldVersion": "3.0.15-1", "Version": "3.0.16-1"},
        ],
    )


LOGIN_PAGE = """<html><head><script>
var logonInfo = new Array(
0,
0,0);
</script></head><body><form action="/logon.cgi" method="post"></form></body></html>"""


def _mock_switch(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{SWITCH_URL}/", text=LOGIN_PAGE)
    aioclient_mock.post(
        f"{SWITCH_URL}/logon.cgi",
        text=LOGIN_PAGE,
        cookies={"H_P_SSID": "abc123"},
    )
    aioclient_mock.get(f"{SWITCH_URL}/PortStatisticsRpm.htm", text=PORT_PAGE)
    aioclient_mock.get(f"{SWITCH_URL}/SystemInfoRpm.htm", text=INFO_PAGE)
    aioclient_mock.get(f"{SWITCH_URL}/Logout.htm", text="bye")


def test_parsers() -> None:
    """Config values and switch pages are read generically."""
    assert guest_macs({"net0": "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0"}) == [
        "bc:24:11:aa:bb:cc"
    ]
    assert guest_macs({"net1": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:00:09"}) == [
        "bc:24:11:00:00:09"
    ]
    assert pci_ids("0000:01:00.0,pcie=1") == ["0000:01:00.0"]
    assert pci_ids("01:00") == ["0000:01:00"]
    assert pci_ids("host=02:00.1;02:00.2,x-vga=1") == ["0000:02:00.1", "0000:02:00.2"]
    assert pci_ids("mapping=nics") == ["mapping=nics"]
    ports = parse_ports(PORT_PAGE)
    assert len(ports) == 8
    assert ports[0].link_up and ports[0].speed == "1000M Full"
    assert ports[2].speed == "100M Full" and not ports[1].link_up
    assert not ports[7].enabled
    info = parse_system_info(INFO_PAGE)
    assert info["descriStr"] == "TL-SG108E" and info["hardwareStr"] == "TL-SG108E 6.0"


async def test_connections_merge(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Router ports, VM stack, passthrough NICs and the switch come together."""
    _mock_router(aioclient_mock, updates=True)
    _mock_proxmox(aioclient_mock)
    _mock_switch(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={"router": ROUTER, "connections": [PROXMOX, SWITCH]},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    cis = manager.cis
    by_name = {c.name: c for c in cis.values()}
    by_mac = {
        i.address: c for c in cis.values() for i in c.interfaces if i.kind == "mac"
    }
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}

    # Both router ports belong to the router; no separate items for them.
    router = cis[manager.router_ci_id]
    assert by_mac["00:11:22:33:44:50"] is router
    assert by_mac["00:11:22:33:44:51"] is router
    assert {"192.168.1.1", "10.0.0.64"} <= set(router.ip_addresses)
    assert (router.ci_id, "connected_to", router.ci_id) not in rels

    # The stack: VMs run on the node, the node on the physical host.
    node = next(c for c in cis.values() if c.ci_class == "hypervisor")
    host = by_mac["aa:bb:cc:00:00:02"]
    assert host.ci_class == "hardware"
    assert (node.ci_id, "runs_on", host.ci_id) in rels
    assert "tpl" not in by_name  # templates are skipped
    # The router (same name) and the VM's virtual MAC are the systems in
    # their VMs: each VM is folded into it, which runs on the node.
    assert "fw-a" not in by_name and "store" not in by_name
    fw_vm = router
    store_vm = by_mac["bc:24:11:00:00:01"]
    assert store_vm.ci_class == "virtual_machine"
    assert (fw_vm.ci_id, "runs_on", node.ci_id) in rels
    assert (store_vm.ci_id, "runs_on", node.ci_id) in rels
    assert {m.name for m in store_vm.members} >= {"store"}

    # Two passed-through ports: part of the host, given to the router VM,
    # paired with the router's MACs in order.
    nics = sorted(
        (c for c in cis.values() if any(i.kind == "pci" for i in c.interfaces)),
        key=lambda c: c.name,
    )
    assert [c.name for c in nics] == [
        "I350 Gigabit (0000:01:00.0)",
        "I350 Gigabit (0000:01:00.1)",
    ]
    for nic, mac in zip(nics, ("00:11:22:33:44:50", "00:11:22:33:44:51"), strict=True):
        assert (nic.ci_id, "part_of", host.ci_id) in rels
        assert (nic.ci_id, "passthrough_to", fw_vm.ci_id) in rels
        assert any(
            i.kind == "mac_in_guest" and i.address == mac for i in nic.interfaces
        )

    # The host's own card behind vmbr0 is part of the host; a VM using
    # that bridge is connected through it. Passed-through cards are not.
    eno1 = by_name["eno1 (pve)"]
    assert (eno1.ci_id, "part_of", host.ci_id) in rels
    assert (store_vm.ci_id, "connected_to", eno1.ci_id) in rels
    assert not any(c.name.startswith("vmbr0") for c in cis.values())

    # Physical disks of the node are part of the host.
    ssd = next(c for c in cis.values() if c.serial_number == "S64ANS0T1")
    hdd = next(c for c in cis.values() if c.serial_number == "WD-1")
    assert ssd.name == "Samsung SSD 980 1TB (nvme0n1, pve)"
    assert ssd.storage == {
        "device": "nvme0n1",
        "size": 1000204886016,
        "smart": "PASSED",
        "wearout": 7,
        "type": "nvme",
    }
    assert (ssd.ci_id, "part_of", host.ci_id) in rels
    assert "wearout" not in hdd.storage

    # Updates the router and the Proxmox node know of become problems.
    manager.problems.async_evaluate()
    updates = {
        p.ci_ids[0]: p.details
        for p in manager.problems.problems.values()
        if p.rule == "update_available"
    }
    assert updates[node.ci_id]["latest_version"] == "8.4.5"
    assert updates[node.ci_id]["count"] == 2
    assert updates[router.ci_id]["installed_version"] == "25.7.9"
    storage = {
        p.key.rsplit(":", 1)[-1]: p
        for p in manager.problems.problems.values()
        if p.rule == "storage_problem"
    }
    assert storage["wearout"].ci_ids == [ssd.ci_id]
    assert storage["smart"].ci_ids == [hdd.ci_id]
    assert storage["smart"].severity == "error"

    # The switch item is enriched, not duplicated.
    switch = by_mac["50:91:e3:00:00:01"]
    assert switch.model == "TL-SG108E" and switch.ci_class == "network_device"
    assert switch.connection == "tplink_easy_smart"
    assert len(switch.ports) == 8 and switch.ports[0]["speed"] == "1000M Full"
    assert sum(1 for c in cis.values() if c.model == "TL-SG108E") == 1

    # The Proxmox token can do more than read; no suggestion for set-up items.
    problems = manager.problems.problems
    priv = problems["connection_privileges:pve1"]
    assert priv.details["privileges"] == ["VM.PowerMgmt"]
    assert not [p for p in problems.values() if p.rule == "connect_suggestion"]


async def test_connect_suggestions(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Devices where logging in helps are suggested, not counted as problems."""
    _mock_router(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, options={"router": ROUTER})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    found = {
        p.details["target"]: p
        for p in manager.problems.problems.values()
        if p.rule == "connect_suggestion"
    }
    assert set(found) == {"proxmox", "tplink_easy_smart"}
    assert found["tplink_easy_smart"].severity == "info"
    assert manager.problems.open_count == 0
    state = hass.states.get("sensor.homecmdb_open_problems")
    assert state is not None and state.state == "0"

    # The settings list them, and pre-fill the address when adding.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    assert result["type"] is FlowResultType.MENU
    assert "192.168.1.30" in result["description_placeholders"]["suggestions"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connection_add"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"adapter": "tplink_easy_smart"}
    )
    assert result["step_id"] == "connection_tplink_easy_smart"
    _mock_switch(aioclient_mock)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"url": "192.168.1.30", "username": "admin", "password": "pw"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["connections"][0]["adapter"] == "tplink_easy_smart"
    await hass.async_block_till_done()
    manager = entry.runtime_data
    targets = {
        p.details["target"]
        for p in manager.problems.problems.values()
        if p.rule == "connect_suggestion"
    }
    assert targets == {"proxmox"}


async def test_router_privilege_test(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Missing privileges are shown before saving; saving anyway is possible."""
    aioclient_mock.get(
        f"{ROUTER_URL}/api/diagnostics/system/system_information",
        json={"name": "fw", "versions": []},
    )
    for path in (
        "/api/diagnostics/interface/search_arp",
        "/api/diagnostics/interface/searchArp",
        "/api/diagnostics/interface/search_ndp",
        "/api/diagnostics/interface/searchNdp",
        "/api/firewall/filter/search_rule",
        "/api/firewall/filter/searchRule",
        "/api/core/system/status",
        "/api/dnsmasq/leases/search",
        "/api/unbound/settings/search_host_override",
        "/api/unbound/settings/searchHostOverride",
        "/api/dnsmasq/settings/search_host",
        "/api/dnsmasq/settings/searchHost",
        "/api/interfaces/overview/interfaces_info",
        "/api/interfaces/overview/interfacesInfo",
        "/api/routes/gateway/status",
    ):
        aioclient_mock.get(f"{ROUTER_URL}{path}", status=403)
    aioclient_mock.get(f"{ROUTER_URL}/api/dhcpv4/leases/search_lease", status=404)
    aioclient_mock.get(f"{ROUTER_URL}/api/dhcpv4/leases/searchLease", status=404)
    aioclient_mock.get(f"{ROUTER_URL}/api/kea/leases4/search", json={"rows": []})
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
    assert result["step_id"] == "router_check"
    checks = result["description_placeholders"]["checks"]
    assert "✅ Lobby: Dashboard" in checks
    assert "❌ Diagnostics: ARP Table" in checks
    assert "✅ Services: DHCP: Kea(v4)" in checks
    assert "➖ Services: Dnsmasq DNS/DHCP: Settings" in checks
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"save_anyway": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["router"]["adapter"] == "opnsense"
    await hass.async_block_till_done()  # the reload after saving


async def test_switch_login_variants(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Cookie sessions work; refusals say why; no password after a reset."""
    from custom_components.homecmdb.adapters.easy_smart import SwitchError
    from custom_components.homecmdb.connections import create_connection_adapter

    # Cookie firmware: the session cookie goes along with the next requests.
    _mock_switch(aioclient_mock)
    data = await create_connection_adapter(hass, SWITCH).async_get_data()
    assert data.model == "TL-SG108E"
    port_call = next(c for c in aioclient_mock.mock_calls if "PortStat" in str(c[1]))
    assert port_call[3]["Cookie"] == "H_P_SSID=abc123"
    logon_call = next(c for c in aioclient_mock.mock_calls if "logon.cgi" in str(c[1]))
    assert logon_call[3]["Referer"].endswith("/Logout.htm")

    async def refused(login_page: str, logon_answer: str) -> SwitchError:
        aioclient_mock.clear_requests()
        aioclient_mock.get(f"{SWITCH_URL}/", text=login_page)
        aioclient_mock.post(f"{SWITCH_URL}/logon.cgi", text=logon_answer)
        aioclient_mock.get(f"{SWITCH_URL}/Logout.htm", text="bye")
        try:
            await create_connection_adapter(hass, SWITCH).async_get_data()
        except SwitchError as err:
            return err
        raise AssertionError("no error")

    def page(err: int) -> str:
        return LOGIN_PAGE.replace("new Array(\n0,", f"new Array(\n{err},")

    assert (await refused(LOGIN_PAGE, page(1))).code == "rejected"
    assert (await refused(LOGIN_PAGE, page(3))).code == "busy"
    assert (await refused(LOGIN_PAGE, page(2))).code == "blocked"
    # After a factory reset or with encrypted firmware: no POST at all.
    err = await refused(page(6), LOGIN_PAGE)
    assert err.code == "restored"
    assert not any("logon.cgi" in str(c[1]) for c in aioclient_mock.mock_calls)
    enc = LOGIN_PAGE.replace("<script>", "<script>var encryptType = 1;")
    assert (await refused(enc, LOGIN_PAGE)).code == "encrypted"
    # The login is silently ignored: the data page is the login page again.
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{SWITCH_URL}/", text=LOGIN_PAGE)
    aioclient_mock.post(f"{SWITCH_URL}/logon.cgi", text=LOGIN_PAGE)
    aioclient_mock.get(f"{SWITCH_URL}/PortStatisticsRpm.htm", text=LOGIN_PAGE)
    aioclient_mock.get(f"{SWITCH_URL}/Logout.htm", text="bye")
    try:
        await create_connection_adapter(hass, SWITCH).async_get_data()
    except SwitchError as err2:
        assert err2.code == "rejected"
    else:
        raise AssertionError("no error")


async def test_proxmox_token_without_access(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A token that sees nothing is reported, also in the diagnostics."""
    from custom_components.homecmdb.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    aioclient_mock.get(f"{PVE}/version", json={"data": {"version": "8.4.1"}})
    # The user has no rights: the token's own role does not help then.
    aioclient_mock.get(f"{PVE}/access/permissions", json={"data": {}})
    aioclient_mock.get(f"{PVE}/nodes", json={"data": [{"node": "pve"}]})
    aioclient_mock.get(f"{PVE}/cluster/resources?type=vm", json={"data": []})
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [PROXMOX]})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    manager.problems.async_evaluate()
    problem = manager.problems.problems["connection_failed:pve1"]
    assert problem.severity == "warning"
    assert "API Token Permission" in problem.details["error"]

    diag = await async_get_config_entry_diagnostics(hass, entry)
    conn = diag["connections"]["pve1"]
    assert conn["last_update_success"] is False
    assert "PVEAuditor" in conn["last_error"]
    assert diag["options"]["connections"][0]["token_secret"] == "**REDACTED**"


def test_generic_models_not_searched() -> None:
    """A model like "VM" or "Node" is a kind, not a product."""
    from custom_components.homecmdb.cve import is_generic_model

    assert is_generic_model("VM") and is_generic_model("Node")
    assert is_generic_model("Virtual Machine")
    assert not is_generic_model("Deco M5")
    assert not is_generic_model(None)
