"""Tests for the Proxmox VE layers and relations added by hand."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.proxmox import host_matches, proxmox_kind


def test_name_variants() -> None:
    """ "A (b.lan)" matches both "A" and "b"; plain names ignore case and domain."""
    from custom_components.homecmdb.proxmox import same_name, url_host

    assert same_name("NAS (storage.lan)", "nas")
    assert same_name("NAS (storage.lan)", "STORAGE")
    assert same_name("box.lan", "Box")
    assert not same_name("NAS (storage.lan)", "other")
    assert url_host("http://10.0.0.5:80") == "10.0.0.5"
    assert url_host(None) is None


def test_kind_and_host() -> None:
    """Core and custom integration identifiers are recognised."""
    assert proxmox_kind({("proxmoxve", "abc_node_node/pve")}, "Node") == "node"
    assert proxmox_kind({("proxmoxve", "abc_vm_101")}, "VM") == "vm"
    assert proxmox_kind({("proxmoxve", "abc_container_200")}, None) == "container"
    assert proxmox_kind({("proxmoxve", "abc_storage_local")}, None) == "storage"
    assert proxmox_kind({("proxmoxve", "x_LXC_200")}, None) == "container"
    assert proxmox_kind({("proxmoxve", "x")}, "QEMU") == "vm"
    assert proxmox_kind({("hue", "abc_vm_1")}, "VM") is None
    assert host_matches("192.168.100.10", ["192.168.100.10"], None)
    assert host_matches("pve.lan", [], "PVE")
    assert not host_matches("pve.lan", ["1.2.3.4"], "other")


async def test_proxmox_layers(hass: HomeAssistant) -> None:
    """Host hardware <- node <- VMs/containers <- what runs inside."""
    pve = MockConfigEntry(domain="proxmoxve", data={"host": "192.168.100.10"})
    pve.add_to_hass(hass)
    opn = MockConfigEntry(domain="opnsense")
    opn.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    node = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_node_node/pve")},
        name="pve",
        model="Node",
    )
    vm = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_vm_100")},
        name="OPNsense",
        model="VM",
        entry_type=dr.DeviceEntryType.SERVICE,
        via_device_id=node.id,
    )
    ct = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_container_200")},
        name="immich",
        model="Container",
        entry_type=dr.DeviceEntryType.SERVICE,
        via_device_id=node.id,
    )
    firewall = dev_reg.async_get_or_create(
        config_entry_id=opn.entry_id,
        identifiers={("opnsense", "fw")},
        name="opnsense",
    )

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data

    def ci(device):
        return next(c for c in manager.cis.values() if c.ha_device_id == device.id)

    assert ci(node).ci_class == "hypervisor"
    assert ci(ct).ci_class == "container"
    # The firewall is the system in the VM: one item, on the node.
    fw = ci(firewall)
    assert vm.id in fw.ha_device_ids
    assert not any(c.ha_device_id == vm.id for c in manager.cis.values() if c is not fw)
    assert [m.match for m in fw.members][-1] == ["virtual_machine"]
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (fw.ci_id, "runs_on", ci(node).ci_id) in rels
    assert (ci(ct).ci_id, "runs_on", ci(node).ci_id) in rels
    assert (fw.ci_id, "connected_to", ci(node).ci_id) not in rels

    host = next(c for c in manager.cis.values() if c.name == "pve (host)")
    assert host.ci_class == "hardware" and host.ip_addresses == ["192.168.100.10"]
    assert (ci(node).ci_id, "runs_on", host.ci_id) in rels

    # A stable id across rebuilds, so relations by hand keep pointing at it.
    manager.async_rebuild()
    assert host.ci_id in manager.cis

    # Relations by hand: a NIC passed through to the OPNsense VM.
    nic = manager.async_add_manual("NIC WAN", "hardware")
    manager.async_add_relation(nic, "part_of", host.ci_id)
    manager.async_add_relation(nic, "passthrough_to", fw.ci_id)
    rels = {(r.from_ci, r.type, r.to_ci, r.source) for r in manager.relationships}
    assert (nic, "passthrough_to", fw.ci_id, "manual") in rels
    manager.async_remove_relation(nic, "part_of", host.ci_id)
    assert not any(
        r.type == "part_of" and r.from_ci == nic for r in manager.relationships
    )

    # Split in the panel: the VM is a separate item again, kept apart.
    vm_ci = fw.members[-1].record_id
    manager.async_split(fw.ci_id, vm_ci)
    assert manager.cis[vm_ci].ci_class == "virtual_machine"
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    assert (ci(firewall).ci_id, "runs_on", vm_ci) in rels


async def test_hardware_class_server_runs_on_vm(hass: HomeAssistant) -> None:
    """An integration device named after a VM (with domain) runs on it."""
    pve = MockConfigEntry(domain="proxmoxve", data={"host": "192.168.100.10"})
    pve.add_to_hass(hass)
    omv = MockConfigEntry(domain="openmediavault")
    omv.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_node_node/pve")},
        name="pve",
        model="Node",
    )
    vm = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_vm_101")},
        name="NAS",
        model="VM",  # no via_device: some versions do not link guests
    )
    server = dev_reg.async_get_or_create(
        config_entry_id=omv.entry_id,
        identifiers={("openmediavault", "srv")},
        name="NAS (storage.lan)",
        configuration_url="http://10.0.0.5:80",
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    by_device = {ci.ha_device_id: ci.ci_id for ci in manager.cis.values()}
    # The server is the system in the VM: one item, a virtual machine.
    nas = manager.cis[by_device[server.id]]
    assert nas.ci_class == "virtual_machine"
    assert vm.id not in by_device and vm.id in nas.ha_device_ids
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    node_ci = next(c.ci_id for c in manager.cis.values() if c.name == "pve")
    assert (nas.ci_id, "runs_on", node_ci) in rels

    # The router knows the VM by another name, at the web interface's IP.
    from custom_components.homecmdb.adapters import (
        NetworkClient,
        NetworkSnapshot,
        RouterInfo,
    )

    client = NetworkClient(
        "bc:24:11:00:00:01", ["10.0.0.5"], hostname="other-name", online=True
    )
    manager.async_set_network(
        NetworkSnapshot(router=RouterInfo(name="router"), clients={client.mac: client})
    )
    rels = {(r.from_ci, r.type, r.to_ci) for r in manager.relationships}
    net_ci = next(c for c in manager.cis.values() if c.hostname == "other-name")
    # An address alone is no proof: a suggestion, not a relation.
    assert (net_ci.ci_id, "runs_on", nas.ci_id) not in rels
    (sug,) = manager.suggestions
    assert {sug.ci_a, sug.ci_b} == {net_ci.ci_id, nas.ci_id}
    assert sug.reason == "vm_address"
    manager.async_merge([sug.ci_a, sug.ci_b])
    assert manager.shown_as(net_ci.ci_id) == manager.shown_as(nas.ci_id)


async def _vm_seen_twice(
    hass: HomeAssistant, domain: str, name: str, maker: str, url: str
):
    """A VM, the router's view of it and an integration's device for it."""
    from custom_components.homecmdb.adapters import (
        NetworkClient,
        NetworkSnapshot,
        RouterInfo,
    )

    pve = MockConfigEntry(domain="proxmoxve", data={"host": "192.168.100.2"})
    pve.add_to_hass(hass)
    src = MockConfigEntry(domain=domain)
    src.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_node_node/pve")},
        name="pve",
        model="Node",
    )
    dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_vm_101")},
        name="box",
        model="VM",
    )
    device = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={(domain, "srv")},
        name=name,
        manufacturer=maker,
        configuration_url=url,
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    client = NetworkClient(
        "bc:24:11:00:00:01", ["10.0.0.5"], hostname="box", online=True
    )
    manager.async_set_network(
        NetworkSnapshot(router=RouterInfo(name="router"), clients={client.mac: client})
    )
    net = next(c for c in manager.cis.values() if c.hostname == "box")
    ha = next(c for c in manager.cis.values() if device.id in c.ha_device_ids)
    assert net.ci_id != ha.ci_id
    return manager, net.ci_id, ha.ci_id


def _pairs(manager) -> dict[frozenset[str], str]:
    return {frozenset((s.ci_a, s.ci_b)): s.reason for s in manager.suggestions}


async def test_same_vm_is_suggested_and_relations_move(hass: HomeAssistant) -> None:
    """Two views of the system in one VM: suggested, and nothing is lost."""
    manager, net, ha = await _vm_seen_twice(
        hass,
        "openmediavault",
        "Box (openmediavault.lan)",
        "OpenMediaVault",
        "http://10.0.0.5:80",
    )
    assert _pairs(manager) == {frozenset((net, ha)): "same_vm"}

    backup = manager.async_add_manual("Backup", "service")
    manager.async_add_relation(backup, "depends_on", net)
    manager.async_add_relation(backup, "depends_on", ha)

    def by_hand() -> list[str]:
        return [
            r.to_ci
            for r in manager.relationships
            if r.from_ci == backup and r.type == "depends_on"
        ]

    assert sorted(by_hand()) == sorted((net, ha))
    merged = manager.async_merge([net, ha])
    assert not manager.suggestions
    assert by_hand() == [merged]  # moved along, and only once
    gone = net if merged == ha else ha
    manager.async_split(merged, gone)
    assert sorted(by_hand()) == sorted((net, ha))  # and back
    assert not manager.suggestions  # split is the answer
    merged = manager.async_merge([net, ha])
    manager.async_remove_relation(backup, "depends_on", merged)
    assert by_hand() == []


async def test_same_vm_dismissed(hass: HomeAssistant) -> None:
    manager, net, ha = await _vm_seen_twice(
        hass, "openmediavault", "Box (nas.lan)", "OpenMediaVault", "http://10.0.0.5"
    )
    assert _pairs(manager)
    manager.async_dismiss(net, ha)
    assert not manager.suggestions


async def test_program_on_vm_is_not_suggested(hass: HomeAssistant) -> None:
    """A program named after its VM stays a separate item."""
    manager, *_ = await _vm_seen_twice(
        hass, "someapp", "Box", "SomeApp", "http://10.0.0.5:8080"
    )
    assert not manager.suggestions


async def test_other_address_is_not_suggested(hass: HomeAssistant) -> None:
    manager, *_ = await _vm_seen_twice(
        hass, "openmediavault", "Box (nas.lan)", "OpenMediaVault", "http://10.0.0.9"
    )
    assert not manager.suggestions
