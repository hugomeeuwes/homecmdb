"""Tests for the Proxmox VE layers and relations added by hand."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
        via_device=("proxmoxve", f"{pve.entry_id}_node_node/pve"),
    )
    ct = dev_reg.async_get_or_create(
        config_entry_id=pve.entry_id,
        identifiers={("proxmoxve", f"{pve.entry_id}_container_200")},
        name="immich",
        model="Container",
        entry_type=dr.DeviceEntryType.SERVICE,
        via_device=("proxmoxve", f"{pve.entry_id}_node_node/pve"),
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
    assert (net_ci.ci_id, "runs_on", nas.ci_id) in rels
