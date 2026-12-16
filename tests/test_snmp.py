"""Tests for the SNMP client and the managed-switch connection."""

import pytest

from custom_components.homecmdb.adapters import CONNECTION_ADAPTERS, AdapterError, snmp
from custom_components.homecmdb.adapters.snmp_switch import (
    BASE_BRIDGE_ADDRESS,
    SYS_DESCR,
    SYS_NAME,
    SYS_OBJECT_ID,
    SnmpSwitchAdapter,
    build_data,
)


def test_key_localization_rfc3414() -> None:
    """RFC 3414 A.3.1 and A.3.2 test vectors."""
    engine = bytes.fromhex("000000000000000000000002")
    assert (
        snmp.localized_key("md5", "maplesyrup", engine).hex()
        == "526f5eed9fcce26f8964c2930787d82b"
    )
    assert (
        snmp.localized_key("sha1", "maplesyrup", engine).hex()
        == "6695febc9288e36282235fc7151f128497b38f3f"
    )


def _response_v2c(request_id: int, binds: list[tuple[str, bytes]]) -> bytes:
    """A v2c response as an agent would send it."""
    encoded = b"".join(snmp.ber_seq(snmp.ber_oid(o), v) for o, v in binds)
    pdu = snmp.tlv(
        snmp.RESPONSE,
        snmp.ber_int(request_id)
        + snmp.ber_int(0)
        + snmp.ber_int(0)
        + snmp.tlv(0x30, encoded),
    )
    return snmp.ber_seq(snmp.ber_int(1), snmp.ber_octets(b"public"), pdu)


def test_v2c_roundtrip() -> None:
    """Requests encode; responses decode with types."""
    codec = snmp.V2cCodec("public")
    message = codec.encode(7, snmp.GETBULK, ["1.3.6.1.2.1.1"], 25)
    assert message.startswith(b"\x30") and b"public" in message
    reply = codec.decode(
        _response_v2c(
            7,
            [
                ("1.3.6.1.2.1.1.5.0", snmp.ber_octets(b"core-sw")),
                ("1.3.6.1.2.1.2.2.1.8.1", snmp.ber_int(1)),
                (
                    "1.3.6.1.2.1.31.1.1.1.15.1",
                    snmp.tlv(0x42, (1000).to_bytes(2, "big")),
                ),
                ("1.3.6.1.2.1.1.2.0", snmp.ber_oid("1.3.6.1.4.1.9.1.1")),
                ("1.3.6.1.2.1.1.9", snmp.tlv(0x82, b"")),
            ],
        )
    )
    assert reply.request_id == 7 and reply.error == 0
    values = {o: v for o, _, v in reply.binds}
    assert values["1.3.6.1.2.1.1.5.0"] == b"core-sw"
    assert values["1.3.6.1.2.1.2.2.1.8.1"] == 1
    assert values["1.3.6.1.2.1.31.1.1.1.15.1"] == 1000
    assert values["1.3.6.1.2.1.1.2.0"] == "1.3.6.1.4.1.9.1.1"
    assert values["1.3.6.1.2.1.1.9"] is None


def test_v3_message_authenticates_and_encrypts() -> None:
    """A v3 request is signed and its PDU encrypted; a reply decodes."""
    codec = snmp.V3Codec("admin", "sha256", "authkey256", "aes", "privkey256")
    codec.engine_id = bytes.fromhex("80004fb805766d0dceb6c0")
    codec.boots, codec._time, codec._time_at = 3, 100, 0
    message = codec.encode(42, snmp.GET, ["1.3.6.1.2.1.1.5.0"], 0)
    assert b"admin" in message
    assert snmp.ber_oid("1.3.6.1.2.1.1.5.0") not in message  # encrypted
    # An agent's reply is built the same way (here by the same codec).
    answer = codec.encode(42, snmp.RESPONSE, ["1.3.6.1.2.1.1.5.0"], 0)
    reply = codec.decode(answer)
    assert reply.request_id == 42 and reply.engine_id == codec.engine_id
    assert reply.binds == [("1.3.6.1.2.1.1.5.0", 0x05, None)]
    with pytest.raises(ValueError):
        # Tampered: authentication fails.
        codec.decode(answer[:-1] + bytes([answer[-1] ^ 1]))


class FakeClient:
    """Answers walks and gets from a dict of OID -> value."""

    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def get(self, oids):
        return {o: self.values[o] for o in oids if o in self.values}

    async def walk(self, base):
        prefix = base + "."
        return {
            k[len(prefix) :]: v for k, v in self.values.items() if k.startswith(prefix)
        }


def _mac_index(mac: str) -> str:
    return ".".join(str(int(p, 16)) for p in mac.split(":"))


def _switch_values() -> dict[str, object]:
    pc, ap, uplink_a, uplink_b = (
        "aa:bb:cc:00:00:01",
        "aa:bb:cc:00:00:02",
        "aa:bb:cc:00:00:10",
        "aa:bb:cc:00:00:11",
    )
    values: dict[str, object] = {
        SYS_NAME: b"core-sw",
        SYS_DESCR: b"JetStream 8-Port Gigabit Smart Switch\r\nmore",
        SYS_OBJECT_ID: "1.3.6.1.4.1.11863.5.1",
        BASE_BRIDGE_ADDRESS: bytes.fromhex("0011223344ff"),
    }
    for i in (1, 2, 3):
        values[f"1.3.6.1.2.1.31.1.1.1.1.{i}"] = f"gi{i}".encode()
        values[f"1.3.6.1.2.1.2.2.1.3.{i}"] = 6
        values[f"1.3.6.1.2.1.2.2.1.7.{i}"] = 1
        values[f"1.3.6.1.2.1.2.2.1.8.{i}"] = 1 if i != 3 else 2
        values[f"1.3.6.1.2.1.31.1.1.1.15.{i}"] = 1000
        values[f"1.3.6.1.2.1.17.1.4.1.2.{i}"] = i  # bridge port i = ifIndex i
    values["1.3.6.1.2.1.2.2.1.3.100"] = 24  # loopback: not a port
    fdb = "1.3.6.1.2.1.17.7.1.2.2.1"
    for mac, port, status in [
        (pc, 1, 3),
        (ap, 2, 3),
        (uplink_a, 2, 3),
        (uplink_b, 2, 3),
        ("00:11:22:33:44:ff", 0, 4),  # the switch itself
        ("01:00:5e:00:00:fb", 2, 3),  # multicast
    ]:
        values[f"{fdb}.2.1.{_mac_index(mac)}"] = port
        values[f"{fdb}.3.1.{_mac_index(mac)}"] = status
    lldp = "1.0.8802.1.1.2.1.4.1.1"
    values[f"{lldp}.4.0.2.1"] = 4
    values[f"{lldp}.5.0.2.1"] = bytes.fromhex("aabbcc000099")
    values[f"{lldp}.7.0.2.1"] = b"eth0"
    values[f"{lldp}.9.0.2.1"] = b"deco-living"
    return values


async def test_switch_adapter_reads_ports_macs_and_lldp() -> None:
    """Ports, learned MACs (not self/multicast) and LLDP neighbours."""
    adapter = SnmpSwitchAdapter(None, {"url": "192.168.1.2", "community": "ro"})
    adapter.client = lambda: FakeClient(_switch_values())
    data = await adapter.async_get_data()
    assert data.name == "core-sw"
    assert data.manufacturer == "TP-Link"
    assert data.model == "JetStream 8-Port Gigabit Smart Switch"
    assert data.mac == "00:11:22:33:44:ff"
    assert [p.port for p in data.ports] == ["gi1", "gi2", "gi3"]
    gi1, gi2, gi3 = data.ports
    assert gi1.macs == ["aa:bb:cc:00:00:01"] and gi1.speed == "1G"
    assert "aa:bb:cc:00:00:99" in gi2.macs  # LLDP chassis MAC
    assert "01:00:5e:00:00:fb" not in gi2.macs
    assert gi2.neighbors == ["deco-living (eth0)"]
    assert not gi3.link_up and gi3.speed is None


def test_build_data_dot1d_without_types() -> None:
    """Plain BRIDGE-MIB, no IF types: bridge ports are the ports."""
    data = build_data(
        host="10.0.0.2",
        system={},
        bridge_ports={"1": 10, "2": 11},
        names={"10": b"Port 1", "11": b"Port 2"},
        oper={"10": 1, "11": 1},
        speeds={"10": 100},
        fdb={_mac_index("aa:bb:cc:00:00:05"): 2},
    )
    assert data.name == "10.0.0.2"
    assert [(p.port, p.macs) for p in data.ports] == [
        ("Port 1", []),
        ("Port 2", ["aa:bb:cc:00:00:05"]),
    ]
    assert data.ports[0].speed == "100M"


def test_adapter_options() -> None:
    """Registered; v3 needs a user and long enough keys."""
    assert CONNECTION_ADAPTERS["snmp_switch"] is SnmpSwitchAdapter
    schema = SnmpSwitchAdapter.options_schema({})
    assert schema({"url": "10.0.0.2"})["snmp_version"] == "2c"
    adapter = SnmpSwitchAdapter(None, {"url": "x", "snmp_version": "3"})
    with pytest.raises(AdapterError):
        adapter.codec()
    adapter.config.update(
        {"v3_user": "ro", "auth_protocol": "sha", "auth_key": "short"}
    )
    with pytest.raises(AdapterError):
        adapter.codec()
    adapter.config.update({"auth_key": "longenough", "priv_protocol": "none"})
    assert isinstance(adapter.codec(), snmp.V3Codec)
