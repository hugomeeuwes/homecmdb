"""Tests for the IP overview (IPAM) and the certificate watch."""

import hashlib
import ipaddress
import ssl
import warnings
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.utils import CryptographyDeprecationWarning
from cryptography.x509.oid import NameOID
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.certs import (
    describe_certificate,
    https_target,
    read_certificate_file,
)
from custom_components.homecmdb.const import (
    CONF_CERTS_ENABLED,
    CONF_IPAM_ENABLED,
    DOMAIN,
)
from custom_components.homecmdb.ipam import build_ipam, parse_subnets

from .test_problems import MAC_A, MAC_B, _esp_device, _setup, _snapshot

MAC_C = "00:11:22:00:00:03"
MAC_R = "00:11:22:00:00:fe"


def _client(mac, ip, *, seen="dhcp", online=True, static=False, own=False):
    client = NetworkClient(mac)
    client.merge(ip=ip, online=online, static_lease=static, own=own, seen_in=seen)
    return client


def test_parse_subnets() -> None:
    """Valid IPv4 subnets only, most specific first."""
    nets = parse_subnets("10.0.0.0/16; 192.168.0.7/23, nonsense, fe80::/64")
    assert [str(n) for n in nets] == ["192.168.0.0/23", "10.0.0.0/16"]
    assert parse_subnets("") == []


def test_build_ipam_kinds_and_free_blocks() -> None:
    """Assignment per address, /24 by default, free blocks and sharing."""
    snapshot = _snapshot(
        _client(MAC_R, "192.168.1.1", seen="arp", own=True),
        _client(MAC_A, "192.168.1.10"),
        _client(MAC_B, "192.168.1.11", static=True),
        _client(MAC_C, "192.168.1.11", seen="arp", online=False),
        _client("00:11:22:00:00:04", "192.168.100.5", seen="arp"),
        _client("00:11:22:00:00:05", "8.8.8.8", seen="arp"),
    )
    result = build_ipam({}, snapshot, conflicts={"192.168.1.11"})
    assert [n["subnet"] for n in result] == ["192.168.1.0/24", "192.168.100.0/24"]
    lan = result[0]
    kinds = {(a["ip"], a["mac"]): a["kind"] for a in lan["addresses"]}
    assert kinds[("192.168.1.1", MAC_R)] == "router"
    assert kinds[("192.168.1.10", MAC_A)] == "dhcp"
    assert kinds[("192.168.1.11", MAC_B)] == "reserved"
    assert kinds[("192.168.1.11", MAC_C)] == "fixed"
    shared = [a for a in lan["addresses"] if a["ip"] == "192.168.1.11"]
    assert all(a["shared"] and a["conflict"] for a in shared)
    assert lan["used"] == 3
    assert lan["size"] == 254
    assert lan["free"] == 251
    assert lan["conflicts"] == 1
    assert lan["free_ranges"] == [
        ["192.168.1.2", "192.168.1.9"],
        ["192.168.1.12", "192.168.1.254"],
    ]
    # A configured /23 takes both halves; public addresses are left out.
    result = build_ipam(
        {},
        snapshot,
        subnets=[ipaddress.ip_network("192.168.0.0/23")],
    )
    assert result[0]["subnet"] == "192.168.0.0/23"
    assert result[0]["configured"]
    assert result[0]["size"] == 510


async def test_ipam_websocket_and_module_switch(
    hass: HomeAssistant, hass_ws_client
) -> None:
    """The panel gets the overview; addresses of HA devices count too."""
    manager = await _setup(hass)
    _esp_device(hass, MAC_A)
    manager.async_rebuild()
    manager.async_set_network(_snapshot(_client(MAC_A, "192.168.1.20")))
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/ipam"})
    result = (await client.receive_json())["result"]
    assert result["enabled"] and result["router"]
    address = result["subnets"][0]["addresses"][0]
    assert address["ip"] == "192.168.1.20"
    assert address["name"] == "ESP"
    assert address["ci_id"]

    hass.config_entries.async_update_entry(
        manager.entry, options={**manager.entry.options, CONF_IPAM_ENABLED: False}
    )
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "homecmdb/ipam"})
    assert (await client.receive_json())["result"] == {"enabled": False}


def _certificate(
    days: int, *, self_signed: bool = True, serial: int | None = None
) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "switch.lan")])
    issuer = (
        subject
        if self_signed
        else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Home CA")])
    )
    now = datetime.now(dt_util.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(serial or x509.random_serial_number())
        .not_valid_before(now - timedelta(days=300))
        .not_valid_after(now + timedelta(days=days, hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("switch.lan")]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


@pytest.mark.parametrize("serial", ["zero", "negative"])
def test_certificate_with_invalid_serial(serial, tmp_path) -> None:
    """Read like any other: no warning now, no error in a later library."""
    if serial == "zero":
        good, bad = b"\x02\x01\x11", b"\x02\x01\x00"
        number = 0x11
    else:
        good, bad = b"\x02\x04\x12\x34\x56\x78", b"\x02\x04\x92\x34\x56\x78"
        number = 0x12345678
    for self_signed in (True, False):
        der = _certificate(10, self_signed=self_signed, serial=number)
        broken = der.replace(good, bad, 1)
        assert broken != der
        with pytest.warns(CryptographyDeprecationWarning):
            x509.load_der_x509_certificate(broken)
        path = tmp_path / "cert.pem"
        path.write_text(ssl.DER_cert_to_PEM_cert(broken))
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            info = describe_certificate([broken, broken], frozenset({"CN=Root"}))
            assert read_certificate_file(str(path)) == [broken]
        expected = describe_certificate([der, der], frozenset({"CN=Root"}))
        # The fingerprint is that of the certificate as the device sent it.
        assert info["fingerprint"] == hashlib.sha256(broken).hexdigest()
        assert info | {"fingerprint": ""} == expected | {"fingerprint": ""}


@pytest.mark.parametrize("data", [b"", b"0", b"0\x82\x01", b"no certificate"])
def test_unreadable_certificate(data) -> None:
    """Something else than a certificate gives a ValueError, as before."""
    with pytest.raises(ValueError):
        describe_certificate(data)


def test_https_target_and_describe() -> None:
    """Only https URLs; port defaults to 443."""
    assert https_target("https://192.168.1.5:8443/ui") == ("192.168.1.5", 8443)
    assert https_target("HTTPS://router.lan") == ("router.lan", 443)
    assert https_target("http://192.168.1.5") is None
    assert https_target(None) is None
    info = describe_certificate(_certificate(10))
    assert info["subject"] == "switch.lan"
    assert info["self_signed"]
    assert info["names"] == ["switch.lan"]


async def test_certificate_rule(hass: HomeAssistant, hass_ws_client) -> None:
    """A certificate close to expiry is a warning; expired (CA) is an error."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    manager.async_set_override(ci.ci_id, "configuration_url", "https://10.0.0.5:8443")
    manager.async_rebuild()
    checker = manager.certs
    assert checker.targets() == {ci.ci_id: ("10.0.0.5", 8443)}

    certs = {"der": _certificate(10)}

    async def fake_fetch(host, port):
        if isinstance(certs["der"], Exception):
            raise certs["der"]
        return certs["der"]

    checker.fetch = fake_fetch
    await checker.async_check()
    await hass.async_block_till_done()
    problem = manager.problems.problems[f"certificate_expiring:{ci.ci_id}"]
    assert problem.severity == "warning"
    assert problem.details["days"] == 10
    assert problem.details["self_signed"]

    # Unreachable: the last known certificate stays, with the error.
    certs["der"] = OSError("Connection refused")
    await checker.async_check()
    result = checker.results[ci.ci_id]
    assert result["error"] == "Connection refused"
    assert result["expires"]

    # Expired, from a private CA (like Proxmox's own): still a warning ...
    certs["der"] = _certificate(-3, self_signed=False)
    await checker.async_check()
    await hass.async_block_till_done()
    problem = manager.problems.problems[f"certificate_expiring:{ci.ci_id}"]
    assert problem.severity == "warning"
    assert problem.details["private_ca"] and not problem.details["self_signed"]

    # ... from a public CA: an error.
    with patch(
        "custom_components.homecmdb.certs.public_ca_names",
        return_value=frozenset({"CN=Home CA"}),
    ):
        await checker.async_check()
    await hass.async_block_till_done()
    problem = manager.problems.problems[f"certificate_expiring:{ci.ci_id}"]
    assert problem.severity == "error"

    certs["der"] = _certificate(200)
    await checker.async_check()
    await hass.async_block_till_done()
    assert f"certificate_expiring:{ci.ci_id}" not in manager.problems.problems

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/certs"})
    result = (await client.receive_json())["result"]
    assert result["enabled"]
    assert result["certificates"][ci.ci_id]["days_left"] == 200


async def test_certificate_module_off(hass: HomeAssistant) -> None:
    """Switched off: no checker, no timers."""
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_CERTS_ENABLED: False})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.certs is None


def test_certificate_targets_include_logins() -> None:
    """The router and https connections are watched on their own CI."""
    from types import SimpleNamespace

    from custom_components.homecmdb.certs import CertChecker

    def ci(ci_id, ips, connection=None, url=None):
        return SimpleNamespace(
            ci_id=ci_id,
            ip_addresses=ips,
            hostname=None,
            connection=connection,
            configuration_url=url,
            stale=False,
            disabled=False,
        )

    def coordinator(adapter_type, url, host, base_url=None):
        adapter = SimpleNamespace(
            adapter_type=adapter_type, config={"url": url}, host=host
        )
        if base_url:
            adapter.base_url = base_url
        return SimpleNamespace(adapter=adapter)

    cis = {
        "router": ci("router", ["192.168.1.1"]),
        "pve": ci("pve", ["192.168.100.2"], connection="proxmox"),
        "switch": ci("switch", ["192.168.1.30"], connection="tplink_easy_smart"),
        "nas": ci("nas", ["192.168.1.5"], url="https://nas.local"),
    }
    inventory = SimpleNamespace(
        cis=cis,
        router=SimpleNamespace(
            adapter=SimpleNamespace(base_url="https://192.168.1.1", config={})
        ),
        router_ci_id="router",
        connections={
            "a": coordinator(
                "proxmox",
                "192.168.100.2",
                "192.168.100.2",
                base_url="https://192.168.100.2:8006",
            ),
            "b": coordinator(
                "tplink_easy_smart",
                "192.168.1.30",
                "192.168.1.30",
                base_url="http://192.168.1.30",
            ),
        },
    )
    checker = CertChecker.__new__(CertChecker)
    checker.inventory = inventory
    assert checker.targets() == {
        "nas": ("nas.local", 443),
        "router": ("192.168.1.1", 443),
        "pve": ("192.168.100.2", 8006),
    }


async def test_home_assistant_own_certificate(hass: HomeAssistant, tmp_path) -> None:
    """HA's own certificate is watched on its Core CI, read from its file."""
    from types import SimpleNamespace

    from homeassistant.helpers import device_registry as dr

    manager = await _setup(hass)
    supervisor = MockConfigEntry(domain="hassio")
    supervisor.add_to_hass(hass)
    core = dr.async_get(hass).async_get_or_create(
        config_entry_id=supervisor.entry_id,
        identifiers={("hassio", "core")},
        name="Home Assistant Core",
    )
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == core.id)
    checker = manager.certs
    assert checker.own_target() is None  # no https anywhere

    der = _certificate(20, self_signed=False)
    pem = x509.load_der_x509_certificate(der).public_bytes(serialization.Encoding.PEM)
    path = tmp_path / "fullchain.pem"
    path.write_bytes(pem + pem)
    hass.config.external_url = "https://myhome.duckdns.org:8123"
    hass.http = SimpleNamespace(ssl_certificate=str(path))
    assert checker.targets()[ci.ci_id] == ("myhome.duckdns.org", 8123)

    async def no_network(host, port):
        raise AssertionError("the file should be read instead")

    checker.fetch = no_network
    await checker.async_check()
    result = checker.results[ci.ci_id]
    assert result["file"] == str(path) and not result.get("error")
    assert checker.days_left(ci.ci_id) == 20

    # Without a certificate file (e.g. behind a proxy): the external URL.
    hass.http = SimpleNamespace(ssl_certificate=None)
    seen = []

    async def fetch(host, port):
        seen.append((host, port))
        return der

    checker.fetch = fetch
    await checker.async_check()
    assert seen == [("myhome.duckdns.org", 8123)]
