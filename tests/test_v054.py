"""v0.54: mesh access points after a restart, certificates, Tuya, CVE, updates."""

from datetime import datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.certs import describe_certificate
from custom_components.homecmdb.const import CONF_CVE_ENABLED, DOMAIN
from custom_components.homecmdb.models import Relationship

from .test_problems import _snapshot


async def _setup(hass: HomeAssistant, options=None):
    entry = MockConfigEntry(domain=DOMAIN, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


AP_MAC = "50:91:e3:00:00:01"


def _mesh_node(hass: HomeAssistant, identifier: str):
    src = MockConfigEntry(domain="tplink_deco")
    src.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("tplink_deco", identifier)},
        name="Deco woonkamer",
    )


async def test_access_point_mac_from_identifier(hass: HomeAssistant) -> None:
    """A device identified by its MAC has that MAC, also without trackers."""
    manager = await _setup(hass)
    device = _mesh_node(hass, AP_MAC.upper().replace(":", "-"))
    manager.async_rebuild()
    manager.async_set_network(_snapshot(NetworkClient(AP_MAC, online=True)))
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    assert any(i.kind == "mac" and i.address == AP_MAC for i in ci.interfaces)
    # No separate network-only item for the router's view of it.
    others = {c.ci_id for c in manager.cis.values() if not c.ha_device_id}
    assert others == {manager.router_ci_id}


async def test_learned_access_point_mac_survives_restart(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Before the mesh trackers load again, the router's view is no new device."""
    manager = await _setup(hass)
    device = _mesh_node(hass, "node-1")
    entry = er.async_get(hass).async_get_or_create(
        "device_tracker", "tplink_deco", "deco_main", device_id=device.id
    )
    hass.states.async_set(
        entry.entity_id, "home", {"mac": AP_MAC, "master": True, "bssid_band5": "x"}
    )
    manager.async_rebuild()
    manager.async_set_network(_snapshot(NetworkClient(AP_MAC, online=True)))
    ci_id = next(c.ci_id for c in manager.cis.values() if c.ha_device_id == device.id)
    assert manager._records[ci_id]["learned_macs"] == [AP_MAC]

    # "Restart": the tracker has no state yet, the router reports first.
    hass.states.async_remove(entry.entity_id)
    manager.async_rebuild()
    manager.async_set_network(_snapshot(NetworkClient(AP_MAC, online=True)))
    others = {c.ci_id for c in manager.cis.values() if not c.ha_device_id}
    assert others == {manager.router_ci_id}
    freezer.tick(timedelta(minutes=10))
    manager.problems.async_evaluate()
    assert not [p for p in manager.problems.problems.values() if p.rule == "new_device"]


async def test_new_device_waits_for_grace(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device folded into a known one within minutes never becomes news."""
    manager = await _setup(hass)
    freezer.tick(timedelta(minutes=1))
    mac = "00:11:22:33:44:55"
    manager.async_set_network(_snapshot(NetworkClient(mac, online=True)))
    manager.problems.async_evaluate()
    assert not manager.problems.problems
    # Its integration loads a minute later and claims the MAC.
    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, mac)},
    )
    manager.async_rebuild()
    freezer.tick(timedelta(minutes=10))
    manager.problems.async_evaluate()
    assert not manager.problems.problems


def _cert(subject_type, issuer_type) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(dt_util.UTC)

    def name(kind):
        return x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "pi.hole", _type=kind)]
        )

    cert = (
        x509.CertificateBuilder()
        .subject_name(name(subject_type))
        .issuer_name(name(issuer_type))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


def test_self_signed_with_other_string_types() -> None:
    """Same name written with other string types is still self-signed."""
    from cryptography.x509.name import _ASN1Type

    info = describe_certificate(
        _cert(_ASN1Type.PrintableString, _ASN1Type.UTF8String), frozenset({"x"})
    )
    assert info["self_signed"]
    assert "private_ca" not in info
    assert len(info["fingerprint"]) == 64


async def test_certificate_only_on_the_host_it_belongs_to(hass: HomeAssistant) -> None:
    """VMs and storages linking to the hypervisor do not get its certificate."""
    manager = await _setup(hass)
    src = MockConfigEntry(domain="proxmoxve")
    src.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    url = "https://192.168.100.2:8006"
    node = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("proxmoxve", "node")},
        name="pve",
        configuration_url=url,
    )
    vm = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("proxmoxve", "vm")},
        name="omv",
        configuration_url=url,
        via_device=("proxmoxve", "node"),
    )
    storage = dev_reg.async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("proxmoxve", "storage")},
        name="local-lvm",
        configuration_url=url,
    )
    manager.async_rebuild()
    by_device = {c.ha_device_id: c for c in manager.cis.values()}
    node_ci, vm_ci, st_ci = by_device[node.id], by_device[vm.id], by_device[storage.id]
    manager.relationships.append(
        Relationship(st_ci.ci_id, node_ci.ci_id, "runs_on", "test")
    )
    assert manager.certs.targets() == {node_ci.ci_id: ("192.168.100.2", 8006)}
    # The one with that address wins over the hierarchy.
    vm_ci.ip_addresses.append("192.168.100.2")
    assert set(manager.certs.targets()) == {vm_ci.ci_id}


async def test_tuya_protocol_version_is_no_firmware(hass: HomeAssistant) -> None:
    """Tuya's "3.3" is a protocol version; a real firmware stays."""
    manager = await _setup(hass)
    dev_reg = dr.async_get(hass)
    for domain in ("localtuya", "esphome"):
        src = MockConfigEntry(domain=domain)
        src.add_to_hass(hass)
        dev_reg.async_get_or_create(
            config_entry_id=src.entry_id,
            identifiers={(domain, "plug")},
            name=f"plug {domain}",
            sw_version="3.3",
        )
    manager.async_rebuild()
    firmware = {c.name: c.firmware for c in manager.cis.values()}
    assert firmware["plug localtuya"] is None
    assert firmware["plug esphome"] == "3.3"


async def test_cve_not_applicable(hass: HomeAssistant, hass_ws_client) -> None:
    """A device marked not applicable is not searched or reported."""
    manager = await _setup(hass, {CONF_CVE_ENABLED: True})
    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("esphome", "x")},
        connections={(dr.CONNECTION_NETWORK_MAC, "00:11:22:33:44:66")},
        manufacturer="Acme",
        model="Plug 2000",
        sw_version="1.0",
    )
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    checker = manager.cve
    assert checker.status()["items"][ci.ci_id]["state"] == "pending"
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "homecmdb/cve/set_cpe", "ci_id": ci.ci_id, "not_applicable": True}
    )
    assert (await client.receive_json())["success"]
    assert checker.status()["items"][ci.ci_id]["state"] == "excluded"
    assert ci.ci_id not in checker._candidates()
    checker.async_set_cpe(ci.ci_id, None)
    assert checker.status()["items"][ci.ci_id]["state"] == "pending"


async def test_update_summary_and_no_fake_update(hass: HomeAssistant) -> None:
    """The summary is shown; "on" with the same version is no update."""
    manager = await _setup(hass)
    src = MockConfigEntry(domain="proxmoxve")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("proxmoxve", "n")}, name="pve"
    )
    ent_reg = er.async_get(hass)
    real = ent_reg.async_get_or_create("update", "proxmoxve", "a", device_id=device.id)
    same = ent_reg.async_get_or_create("update", "proxmoxve", "b", device_id=device.id)
    hass.states.async_set(
        real.entity_id,
        "on",
        {
            "installed_version": "9.3.1",
            "latest_version": "9.3.1-p2-d0",
            "release_summary": "2 package updates",
        },
    )
    hass.states.async_set(
        same.entity_id, "on", {"installed_version": "1.0", "latest_version": "1.0"}
    )
    manager.async_rebuild()
    manager.problems.async_evaluate()
    updates = [
        p for p in manager.problems.problems.values() if p.rule == "update_available"
    ]
    assert len(updates) == 1
    assert updates[0].details["release_summary"] == "2 package updates"


def _issued(subject: str, issuer: str, *, aia: bool = False) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(dt_util.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
    )
    if aia:
        builder = builder.add_extension(
            x509.AuthorityInformationAccess(
                [
                    x509.AccessDescription(
                        x509.oid.AuthorityInformationAccessOID.CA_ISSUERS,
                        x509.UniformResourceIdentifier("http://ca.example/i.der"),
                    )
                ]
            ),
            critical=False,
        )
    return builder.sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def test_public_ca_through_intermediate() -> None:
    """A leaf from an intermediate of a public root is not a private CA."""
    roots = frozenset({"CN=Public Root"})
    leaf = _issued("ha.example", "Intermediate YE2")
    intermediate = _issued("Intermediate YE2", "Public Root")
    assert describe_certificate([leaf, intermediate], roots)["private_ca"] is False
    # Only the leaf, but with the marks of a public CA: not called private.
    info = describe_certificate(_issued("ha.example", "Unknown", aia=True), roots)
    assert "private_ca" not in info
    # A home-made CA (like Proxmox's) without those marks is private.
    assert describe_certificate(leaf, roots)["private_ca"] is True
