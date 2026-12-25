"""An IP address that went to another device never ties two devices together."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.adapters.base import lease_end
from custom_components.homecmdb.adapters.devices import (
    KIND_HYPERVISOR,
    KIND_PRINTER,
    DeviceData,
    Guest,
    Node,
    PciDevice,
)
from custom_components.homecmdb.adapters.opnsense import (
    ARP_PATHS,
    DHCP_LEASE_PATHS,
    OPNsenseAdapter,
)
from custom_components.homecmdb.address_use import shared_addresses
from custom_components.homecmdb.const import DOMAIN

VM_MAC = "bc:24:11:00:00:d1"
LAPTOP_MAC = "4c:cf:7c:00:00:65"
OLD_MAC = "4c:cf:7c:00:00:66"
IP = "192.168.100.11"
END = 4102444800


async def _setup(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _snapshot(*clients: NetworkClient) -> NetworkSnapshot:
    return NetworkSnapshot(
        router=RouterInfo(name="router"), clients={c.mac: c for c in clients}
    )


def _proxmox_in_ha(hass: HomeAssistant, vm_name: str):
    """The Proxmox VE integration: one node with one VM."""
    pve = MockConfigEntry(domain="proxmoxve", data={"host": "192.168.100.2"})
    pve.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    node = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", "x_node_node/pve")},
        name="pve",
        model="Node",
    )
    return dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", "x_vm_101")},
        name=vm_name,
        model="VM",
        via_device_id=node.id,
    )


def _connect(manager, data: DeviceData, adapter_type: str = "proxmox") -> None:
    manager.connections["c1"] = SimpleNamespace(
        data=data,
        last_update_success=True,
        last_exception=None,
        excess_privileges=[],
        adapter=SimpleNamespace(adapter_type=adapter_type, host=data.host),
    )


def _proxmox_connection(manager, *guests: Guest) -> None:
    _connect(
        manager,
        DeviceData(
            kind=KIND_HYPERVISOR,
            name="pve",
            nodes=[Node(name="pve")],
            guests=list(guests),
        ),
    )


def _by_mac(manager, mac: str):
    return next(
        c for c in manager.cis.values() if any(i.address == mac for i in c.interfaces)
    )


def _related(manager, a, b) -> bool:
    return any(
        {r.from_ci, r.to_ci} == {a.ci_id, b.ci_id} for r in manager.relationships
    )


def _laptop(**kw) -> NetworkClient:
    return NetworkClient(LAPTOP_MAC, [IP], hostname="Flowlaptop", active_ips=[], **kw)


def _vm_client(**kw) -> NetworkClient:
    return NetworkClient(
        VM_MAC, [IP], hostname="xubuntu", online=True, active_ips=[IP], **kw
    )


@pytest.mark.parametrize("with_connection", [True, False])
async def test_vm_and_reserved_address(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, with_connection: bool
) -> None:
    """The VM uses an address that is reserved for a laptop: two items."""
    vm = _proxmox_in_ha(hass, "Xubuntu")
    manager = await _setup(hass)
    if with_connection:
        _proxmox_connection(
            manager, Guest("101", "Xubuntu", "vm", "pve", True, macs=[VM_MAC])
        )
    manager.async_set_network(_snapshot(_laptop(static_lease=True), _vm_client()))

    machine, laptop = _by_mac(manager, VM_MAC), _by_mac(manager, LAPTOP_MAC)
    assert vm.id in machine.ha_device_ids and machine is not laptop
    assert not laptop.members and laptop.ci_class != "virtual_machine"
    assert not _related(manager, machine, laptop)
    assert machine.ip_addresses == [IP] and not laptop.ip_addresses
    assert laptop.former_ip_addresses == [IP]

    # One notice with both devices, after the grace period.
    assert not [p for p in manager.problems.problems if p.startswith("ip_reused")]
    freezer.tick(timedelta(minutes=21))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    key = f"ip_reused:{IP}:{LAPTOP_MAC},{VM_MAC}"
    problem = manager.problems.problems[key]
    assert problem.ci_ids == [machine.ci_id, laptop.ci_id]
    assert [
        (c["mac"], c["has_it_now"], c["reserved"]) for c in problem.details["clients"]
    ] == [
        (VM_MAC, True, False),
        (LAPTOP_MAC, False, True),
    ]
    assert f"ip_conflict:{IP}" not in manager.problems.problems


async def test_vm_off_and_both_claim(hass: HomeAssistant) -> None:
    """Nobody or both on the address: still no link between the two."""
    _proxmox_in_ha(hass, "Xubuntu")
    manager = await _setup(hass)
    for on in (False, True):
        manager.async_set_network(
            _snapshot(
                NetworkClient(LAPTOP_MAC, [IP], online=on),
                NetworkClient(VM_MAC, [IP], hostname="xubuntu", online=on),
            )
        )
        machine, laptop = _by_mac(manager, VM_MAC), _by_mac(manager, LAPTOP_MAC)
        assert machine is not laptop and not _related(manager, machine, laptop)
        # Not known whose it is: both keep it.
        assert machine.ip_addresses == laptop.ip_addresses == [IP]


async def test_vm_by_mac_not_name(hass: HomeAssistant) -> None:
    """Proxmox tells the MAC: a VM is found under any name, a namesake is not it."""
    vm = _proxmox_in_ha(hass, "Server")
    manager = await _setup(hass)
    guest = Guest("101", "Server", "vm", "pve", True, macs=[VM_MAC])
    _proxmox_connection(manager, guest)
    manager.async_set_network(
        _snapshot(
            NetworkClient(LAPTOP_MAC, ["192.168.1.9"], hostname="server", online=True),
            NetworkClient(VM_MAC, [IP], hostname="other-name", online=True),
        )
    )
    machine, namesake = _by_mac(manager, VM_MAC), _by_mac(manager, LAPTOP_MAC)
    assert vm.id in machine.ha_device_ids and vm.id not in namesake.ha_device_ids
    assert not _related(manager, machine, namesake)

    # With a passed-through card the hypervisor does not know every MAC.
    guest.passthrough = [PciDevice("0000:01:00.0", class_code="0x020000")]
    manager.async_rebuild()
    assert _related(manager, *(_by_mac(manager, m) for m in (VM_MAC, LAPTOP_MAC))) or (
        _by_mac(manager, VM_MAC) is _by_mac(manager, LAPTOP_MAC)
    )


async def test_connection_with_other_mac(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device that says its MAC is not the item that only has its address."""
    manager = await _setup(hass)
    data = DeviceData(
        kind=KIND_PRINTER, name="Printer", host=IP, mac=VM_MAC, own_macs=[VM_MAC]
    )
    _connect(manager, data, "snmp_printer")
    manager.async_set_network(_snapshot(NetworkClient(LAPTOP_MAC, [IP], online=True)))
    assert _by_mac(manager, VM_MAC) is not _by_mac(manager, LAPTOP_MAC)
    freezer.tick(timedelta(minutes=21))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert f"ip_reused:{IP}:{LAPTOP_MAC},{VM_MAC}" in manager.problems.problems

    # Its second network card: the same device.
    data.own_macs = [VM_MAC, LAPTOP_MAC]
    manager.async_rebuild()
    assert _by_mac(manager, LAPTOP_MAC).connection == "snmp_printer"
    assert not manager.address_mismatches


def test_whose_address() -> None:
    """The newest lease, then who uses it, then the reservation, else nobody."""
    a = NetworkClient(LAPTOP_MAC, [IP], active_ips=[], leases={IP: 100.0})
    b = NetworkClient(VM_MAC, [IP], active_ips=[], leases={IP: 200.0})

    def use():
        return shared_addresses({c.mac: c for c in (a, b)})[IP]

    assert (use().current, use().former) == ([VM_MAC], [LAPTOP_MAC])
    # Someone else uses the address of a running lease: both have a claim.
    a.active_ips = [IP]
    assert use().current == [VM_MAC, LAPTOP_MAC] and use().disputed
    # Without a lease, whoever uses it has it, also when it is reserved.
    a.leases, b.leases, b.reserved_ips = {}, {}, [IP]
    assert (use().current, use().former) == ([LAPTOP_MAC], [VM_MAC])
    a.active_ips = []
    assert use().current == [VM_MAC]
    a.leases, b.reserved_ips = {IP: 100.0}, []
    a.active_ips, b.leases = [], {IP: 100.0}
    assert use().current == use().former == []
    assert lease_end("2026/12/25 11:00:00") > lease_end("2026/12/25 10:00:00")
    assert lease_end(1798196400) == 1798196400 and lease_end("") is None


async def test_opnsense_leases() -> None:
    """ISC says "online" for the address, whoever has it: ARP knows better."""

    def row(mac: str, ends: str) -> dict:
        return {
            "address": IP,
            "mac": mac,
            "type": "dynamic",
            "status": "online",
            "state": "active",
            "ends": ends,
        }

    answers = {
        ARP_PATHS: [{"mac": VM_MAC, "ip": IP, "expired": False}],
        DHCP_LEASE_PATHS[0]: [
            row(LAPTOP_MAC, "2026/12/25 09:00:00"),
            row(VM_MAC, "2026/12/25 12:00:00"),
        ],
        DHCP_LEASE_PATHS[1]: [
            {"address": "192.168.1.8", "hwaddr": VM_MAC, "expire": END, "state": 0},
            # Kea keeps old leases in its list: expired, or state 2.
            {"address": "192.168.1.7", "hwaddr": OLD_MAC, "expire": 1798, "state": 0},
            {"address": "192.168.1.6", "hwaddr": OLD_MAC, "expire": END, "state": 2},
            {
                "address": "192.168.1.5",
                "hwaddr": VM_MAC,
                "expire": END,
                "is_reserved": ["hwaddr"],
            },
        ],
    }

    async def rows(paths):
        return answers.get(paths, [])

    adapter = OPNsenseAdapter(None, {"url": "https://192.168.1.1"})
    with patch.object(adapter, "_safe_rows", rows):
        clients = await adapter.async_get_clients()
        assert clients[VM_MAC].active_ips == [IP] and clients[VM_MAC].online
        assert not clients[LAPTOP_MAC].active_ips and not clients[LAPTOP_MAC].online
        assert clients[VM_MAC].leases[IP] > clients[LAPTOP_MAC].leases[IP]
        assert clients[VM_MAC].leases["192.168.1.8"] == END
        assert clients[VM_MAC].reserved_ips == ["192.168.1.5"]
        assert OLD_MAC not in clients
        assert shared_addresses(clients)[IP].current == [VM_MAC]

        # Without the ARP table the lease's own status is all there is.
        answers[ARP_PATHS] = []
        assert (await adapter.async_get_clients())[LAPTOP_MAC].online


# --- The case this was made for, step by step --------------------------------


def _reuse(manager) -> list:
    return [p for p in manager.problems.problems.values() if p.rule == "ip_reused"]


async def _later(hass: HomeAssistant, freezer, **kw) -> None:
    freezer.tick(timedelta(**kw))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_vm_starts_on_earlier_address(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The router forgot the old device: no merge, but a notice for a while."""
    _proxmox_in_ha(hass, "Xubuntu")
    manager = await _setup(hass)
    _proxmox_connection(
        manager, Guest("300", "Xubuntu", "vm", "pve", True, macs=[VM_MAC])
    )
    manager.async_set_network(_snapshot(NetworkClient(LAPTOP_MAC, [IP], online=True)))
    old_id = _by_mac(manager, LAPTOP_MAC).ci_id
    await _later(hass, freezer, hours=1)

    manager.async_set_network(_snapshot(_vm_client(leases={IP: float(END)})))
    machine, laptop = _by_mac(manager, VM_MAC), _by_mac(manager, LAPTOP_MAC)
    assert laptop.ci_id == old_id and machine is not laptop
    assert not _related(manager, machine, laptop)
    assert laptop.former_ip_addresses == [IP] and not laptop.ip_addresses
    # "Runs on pve", under its own name.
    node = next(c for c in manager.cis.values() if c.ci_class == "hypervisor")
    assert any(
        (r.from_ci, r.type, r.to_ci) == (machine.ci_id, "runs_on", node.ci_id)
        for r in manager.relationships
    )

    await _later(hass, freezer, minutes=21)
    (problem,) = _reuse(manager)
    now, before = problem.details["clients"]
    assert (now["mac"], now["online"], now["last_seen"]) == (VM_MAC, True, None)
    assert (before["mac"], before["last_seen"]) == (LAPTOP_MAC, laptop.last_seen)
    assert before["last_seen"] and not before["has_it_now"]
    await _later(hass, freezer, days=8)
    manager.async_set_network(_snapshot(_vm_client()))
    assert not _reuse(manager)

    # The old device returns with the address: it is no longer "before".
    manager.async_set_network(_snapshot(NetworkClient(LAPTOP_MAC, [IP], online=True)))
    assert not _by_mac(manager, LAPTOP_MAC).former_ip_addresses


async def test_same_mac_new_address(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device with a new address stays one item; its old address is free."""
    manager = await _setup(hass)
    manager.async_set_network(_snapshot(NetworkClient(LAPTOP_MAC, [IP], online=True)))
    ci_id = _by_mac(manager, LAPTOP_MAC).ci_id
    manager.async_set_network(
        _snapshot(
            NetworkClient(LAPTOP_MAC, ["192.168.100.12"], online=True),
            NetworkClient(OLD_MAC, [IP], online=True),
        )
    )
    await _later(hass, freezer, minutes=21)
    moved = _by_mac(manager, LAPTOP_MAC)
    assert moved.ci_id == ci_id and moved.ip_addresses == ["192.168.100.12"]
    assert not _reuse(manager)


async def test_several_items_on_one_host(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Programs on a server, and its second card, are no reused address."""
    for name in ("Photos", "Files"):
        source = MockConfigEntry(domain=name.lower(), data={"host": IP})
        source.add_to_hass(hass)
        dr.async_get(hass).async_get_or_create(
            config_entry_id=source.entry_id,
            identifiers={(name.lower(), "1")},
            name=name,
            configuration_url=f"http://{IP}:8080",
        )
    source = MockConfigEntry(domain="nas")
    source.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("nas", "1")},
        connections={("mac", VM_MAC), ("mac", OLD_MAC)},
        name="Server",
    )
    manager = await _setup(hass)
    manager.async_set_network(
        _snapshot(
            NetworkClient(VM_MAC, [IP, "192.168.100.13"], online=True),
            NetworkClient(OLD_MAC, [IP]),
        )
    )
    await _later(hass, freezer, minutes=21)
    assert not _reuse(manager)
    assert _by_mac(manager, VM_MAC).ip_addresses == [IP, "192.168.100.13"]


async def test_splits_and_merges_stay(hass: HomeAssistant) -> None:
    """What the user split or merged by hand is not undone by addresses."""
    vm = _proxmox_in_ha(hass, "Xubuntu")
    app = MockConfigEntry(domain="mobile_app")
    app.add_to_hass(hass)
    phone_app = dr.async_get(hass).async_get_or_create(
        config_entry_id=app.entry_id, identifiers={("mobile_app", "1")}, name="Work"
    )
    manager = await _setup(hass)
    _proxmox_connection(
        manager, Guest("300", "Xubuntu", "vm", "pve", True, macs=[VM_MAC])
    )
    manager.async_set_network(_snapshot(_laptop(), _vm_client()))
    machine, laptop = _by_mac(manager, VM_MAC), _by_mac(manager, LAPTOP_MAC)

    # By hand: the laptop is the device of the app, the VM is not "xubuntu".
    in_app = next(c for c in manager.cis.values() if c.ha_device_id == phone_app.id)
    manager.async_merge([laptop.ci_id, in_app.ci_id])
    vm_record = next(m.record_id for m in machine.members if m.ha_device_id == vm.id)
    manager.async_split(machine.ci_id, vm_record)
    links, splits = set(manager._links), set(manager._splits)
    assert links and splits

    manager.async_set_network(_snapshot(_laptop(), _vm_client(leases={IP: 9e9})))
    laptop = _by_mac(manager, LAPTOP_MAC)
    assert phone_app.id in laptop.ha_device_ids
    assert vm.id not in _by_mac(manager, VM_MAC).ha_device_ids
    assert not _related(manager, laptop, manager.cis[vm_record])
    assert (manager._links, manager._splits) == (links, splits)


async def test_old_item_can_be_deleted(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Old, no lease, still listed: not on the network, and gone when deleted."""
    manager = await _setup(hass)
    vm = _vm_client(leases={IP: float(END)})
    manager.async_set_network(_snapshot(_laptop(), vm))
    laptop = _by_mac(manager, LAPTOP_MAC)
    assert laptop.present_in_network and not laptop.removable  # not old yet
    freezer.tick(timedelta(days=40))
    manager.async_set_network(_snapshot(_laptop(static_lease=True), vm))
    laptop = _by_mac(manager, LAPTOP_MAC)
    assert laptop.stale and laptop.present_in_network and not laptop.removable

    manager.async_set_network(_snapshot(_laptop(), vm))
    laptop = _by_mac(manager, LAPTOP_MAC)
    assert laptop.stale and not laptop.present_in_network and laptop.removable
    assert not any(r.from_ci == laptop.ci_id for r in manager.relationships)
    manager.async_remove_gone(laptop.ci_id)
    manager.async_set_network(_snapshot(_laptop(), vm))
    assert laptop.ci_id not in manager.cis
    assert LAPTOP_MAC in manager._data_to_save()["forgotten"]

    # Really back: a new item.
    manager.async_set_network(
        _snapshot(NetworkClient(LAPTOP_MAC, ["192.168.100.12"], online=True), vm)
    )
    assert _by_mac(manager, LAPTOP_MAC).online and not manager._forgotten
    assert dt_util.parse_datetime(_by_mac(manager, LAPTOP_MAC).first_seen)
