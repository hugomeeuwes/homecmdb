"""Managed switch connection over SNMP (v2c or v3), read only.

Most managed switches (Cisco, HPE/Aruba, Netgear, TP-Link JetStream/Omada,
Zyxel, D-Link, MikroTik, UniFi, ...) answer the standard MIBs:

* SNMPv2-MIB ``system``: name, description and vendor (sysObjectID);
* IF-MIB: port names, type, state and speed;
* BRIDGE-MIB / Q-BRIDGE-MIB: which MAC address was learned on which port
  (``dot1qTpFdbPort``, else ``dot1dTpFdbPort``), mapped to interfaces with
  ``dot1dBasePortIfIndex``;
* LLDP-MIB, when the switch has LLDP on: the neighbour on each port (name,
  port and chassis MAC), which links switches and access points directly.

HomeCMDB places each device on the port where its MAC is most specific (an
uplink port carries many MACs). It only reads: give it a read-only community
or a v3 user with a read-only view.
"""

from __future__ import annotations

from typing import Any, ClassVar

import aiohttp
import voluptuous as vol
from homeassistant.helpers import selector

from .base import AdapterError, normalize_mac
from .devices import KIND_SWITCH, DeviceAdapter, DeviceData, PortInfo
from .snmp import AUTH_PROTOCOLS, PRIV_PROTOCOLS, SnmpClient, V2cCodec, V3Codec

CONF_HOST = "url"  # same key as other connections (used to find the CI)
CONF_PORT = "port"
CONF_VERSION = "snmp_version"
CONF_COMMUNITY = "community"
CONF_USER = "v3_user"
CONF_AUTH_PROTOCOL = "auth_protocol"
CONF_AUTH_KEY = "auth_key"
CONF_PRIV_PROTOCOL = "priv_protocol"
CONF_PRIV_KEY = "priv_key"

NONE = "none"

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
BASE_BRIDGE_ADDRESS = "1.3.6.1.2.1.17.1.1.0"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_TYPE = "1.3.6.1.2.1.2.2.1.3"
IF_PHYS_ADDRESS = "1.3.6.1.2.1.2.2.1.6"
IF_SPEED = "1.3.6.1.2.1.2.2.1.5"
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"
BASE_PORT_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"
TP_FDB_PORT = "1.3.6.1.2.1.17.4.3.1.2"
TP_FDB_STATUS = "1.3.6.1.2.1.17.4.3.1.3"
Q_TP_FDB_PORT = "1.3.6.1.2.1.17.7.1.2.2.1.2"
Q_TP_FDB_STATUS = "1.3.6.1.2.1.17.7.1.2.2.1.3"
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"
LLDP_CHASSIS_SUBTYPE = f"{LLDP_REM}.4"
LLDP_CHASSIS_ID = f"{LLDP_REM}.5"
LLDP_PORT_SUBTYPE = f"{LLDP_REM}.6"
LLDP_PORT_ID = f"{LLDP_REM}.7"
LLDP_PORT_DESC = f"{LLDP_REM}.8"
LLDP_SYS_NAME = f"{LLDP_REM}.9"

# ethernetCsmacd, iso88023Csmacd, fastEther, gigabitEthernet, ...
ETHERNET_TYPES = {6, 7, 62, 69, 117}
#: dot1dTpFdbStatus values that are not a learned neighbour.
FDB_SKIP = {2, 4}  # invalid, self
LLDP_MAC = 4  # chassis/port id subtype "macAddress"

#: IANA enterprise numbers (sysObjectID 1.3.6.1.4.1.<n>) of switch makers.
ENTERPRISES = {
    9: "Cisco",
    11: "HPE",
    171: "D-Link",
    674: "Dell",
    890: "Zyxel",
    1916: "Extreme Networks",
    2011: "Huawei",
    2636: "Juniper",
    4413: "Broadcom",
    4526: "Netgear",
    6027: "Dell",
    6486: "Alcatel-Lucent",
    11863: "TP-Link",
    14823: "Aruba",
    14988: "MikroTik",
    25506: "H3C",
    30065: "Arista",
    41112: "Ubiquiti",
}

VERSIONS = ["2c", "3"]


def _text(value: Any) -> str | None:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace").strip("\x00 \r\n") or None
    return str(value).strip() or None if value is not None else None


def _mac_bytes(value: Any) -> str | None:
    """A MAC address from a 6-byte octet string (or text)."""
    if isinstance(value, bytes):
        if len(value) == 6:
            return normalize_mac(value.hex())
        value = value.decode("ascii", "ignore")
    return normalize_mac(value) if isinstance(value, str) else None


def _mac_from_index(index: str) -> str | None:
    parts = index.split(".")[-6:]
    if len(parts) != 6:
        return None
    try:
        return normalize_mac("".join(f"{int(p):02x}" for p in parts))
    except ValueError:
        return None


def _unicast(mac: str) -> bool:
    return not int(mac[:2], 16) & 1


def _speed(mbps: Any) -> str | None:
    if not isinstance(mbps, int) or mbps <= 0:
        return None
    return f"{mbps // 1000}G" if mbps >= 1000 and mbps % 1000 == 0 else f"{mbps}M"


def vendor(object_id: Any) -> str | None:
    """The maker from sysObjectID, when known."""
    text = _text(object_id) or ""
    prefix = "1.3.6.1.4.1."
    if not text.startswith(prefix):
        return None
    number = text[len(prefix) :].split(".")[0]
    return ENTERPRISES.get(int(number)) if number.isdigit() else None


class SnmpSwitchAdapter(DeviceAdapter):
    """Ports, the MACs learned on them and LLDP neighbours, from any switch."""

    adapter_type: ClassVar[str] = "snmp_switch"
    name: ClassVar[str] = "Managed switch (SNMP)"
    kind: ClassVar[str] = KIND_SWITCH

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        """Store the options (the HTTP session is not used)."""
        super().__init__(session, config)

    @classmethod
    def options_schema(cls, defaults: dict[str, Any]) -> vol.Schema:
        """Address, version, community or v3 user and keys."""

        def choice(options: list[str], key: str) -> selector.SelectSelector:
            return selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=options,
                    translation_key=key,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        password = selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )
        return vol.Schema(
            {
                vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                vol.Required(
                    CONF_VERSION, default=defaults.get(CONF_VERSION, "2c")
                ): choice(VERSIONS, "snmp_version"),
                vol.Optional(
                    CONF_COMMUNITY, default=defaults.get(CONF_COMMUNITY, "public")
                ): str,
                vol.Optional(CONF_USER, default=defaults.get(CONF_USER, "")): str,
                vol.Optional(
                    CONF_AUTH_PROTOCOL,
                    default=defaults.get(CONF_AUTH_PROTOCOL, "sha256"),
                ): choice([NONE, *AUTH_PROTOCOLS], "snmp_auth_protocol"),
                vol.Optional(
                    CONF_AUTH_KEY, default=defaults.get(CONF_AUTH_KEY, "")
                ): password,
                vol.Optional(
                    CONF_PRIV_PROTOCOL, default=defaults.get(CONF_PRIV_PROTOCOL, "aes")
                ): choice([NONE, *PRIV_PROTOCOLS], "snmp_priv_protocol"),
                vol.Optional(
                    CONF_PRIV_KEY, default=defaults.get(CONF_PRIV_KEY, "")
                ): password,
                vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, 161)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
            }
        )

    def codec(self) -> V2cCodec | V3Codec:
        """How to talk to the switch, from the options."""
        if str(self.config.get(CONF_VERSION) or "2c") != "3":
            return V2cCodec(str(self.config.get(CONF_COMMUNITY) or "public"))
        user = str(self.config.get(CONF_USER) or "")
        if not user:
            raise AdapterError("SNMP v3 needs a user name")
        auth = self.config.get(CONF_AUTH_PROTOCOL)
        priv = self.config.get(CONF_PRIV_PROTOCOL)
        auth = None if auth in (None, "", NONE) else str(auth)
        priv = None if priv in (None, "", NONE) else str(priv)
        auth_key = str(self.config.get(CONF_AUTH_KEY) or "")
        priv_key = str(self.config.get(CONF_PRIV_KEY) or "")
        if auth and len(auth_key) < 8:
            raise AdapterError("The authentication key needs at least 8 characters")
        if priv and len(priv_key) < 8:
            raise AdapterError("The privacy key needs at least 8 characters")
        return V3Codec(user, auth, auth_key, priv, priv_key)

    def client(self) -> SnmpClient:
        """An SNMP client for this switch (replaced in tests)."""
        if not self.host:
            raise AdapterError("No address")
        return SnmpClient(
            self.host, self.codec(), int(self.config.get(CONF_PORT) or 161)
        )

    async def async_get_data(self) -> DeviceData:
        """Read system, interfaces, the forwarding table and LLDP."""
        async with self.client() as snmp:
            system = await snmp.get([SYS_NAME, SYS_DESCR, SYS_OBJECT_ID])
            tables: dict[str, dict[str, Any]] = {}
            tables["names"] = await snmp.walk(IF_NAME) or await snmp.walk(IF_DESCR)
            tables["types"] = await snmp.walk(IF_TYPE)
            tables["admin"] = await snmp.walk(IF_ADMIN)
            tables["oper"] = await snmp.walk(IF_OPER)
            tables["speeds"] = await snmp.walk(IF_HIGH_SPEED)
            if not tables["speeds"]:
                tables["speeds"] = {
                    k: v // 1_000_000
                    for k, v in (await snmp.walk(IF_SPEED)).items()
                    if isinstance(v, int)
                }
            tables["own_macs"] = await snmp.walk(IF_PHYS_ADDRESS)
            tables["bridge_ports"] = await snmp.walk(BASE_PORT_IFINDEX)
            fdb = await snmp.walk(Q_TP_FDB_PORT)
            status = await snmp.walk(Q_TP_FDB_STATUS) if fdb else {}
            if not fdb:
                fdb = await snmp.walk(TP_FDB_PORT)
                status = await snmp.walk(TP_FDB_STATUS) if fdb else {}
            tables["fdb"], tables["fdb_status"] = fdb, status
            tables["lldp_names"] = await snmp.walk(LLDP_SYS_NAME)
            tables["lldp_chassis_type"] = await snmp.walk(LLDP_CHASSIS_SUBTYPE)
            tables["lldp_chassis"] = await snmp.walk(LLDP_CHASSIS_ID)
            tables["lldp_port_type"] = await snmp.walk(LLDP_PORT_SUBTYPE)
            tables["lldp_ports"] = await snmp.walk(LLDP_PORT_ID)
            tables["lldp_port_desc"] = await snmp.walk(LLDP_PORT_DESC)
            try:
                base = await snmp.get([BASE_BRIDGE_ADDRESS])
            except AdapterError:
                base = {}
        return build_data(
            host=self.host,
            system=system,
            bridge_mac=base.get(BASE_BRIDGE_ADDRESS),
            **tables,
        )


def _lldp_neighbors(
    tables: dict[str, dict[str, Any]], to_if: dict[str, str]
) -> dict[str, list[tuple[str, str | None]]]:
    """Per ifIndex: (label, chassis MAC) of each LLDP neighbour.

    The index is timeMark.localPortNum.remIndex. The local port number is a
    bridge port on most switches (as the MIB advises), else an ifIndex.
    """
    found: dict[str, list[tuple[str, str | None]]] = {}
    keys = set(tables.get("lldp_names", {})) | set(tables.get("lldp_chassis", {}))
    for index in sorted(keys):
        parts = index.split(".")
        if len(parts) < 3:
            continue
        local = parts[-2]
        if_index = to_if.get(local, local)
        mac = None
        if tables.get("lldp_chassis_type", {}).get(index) == LLDP_MAC:
            mac = _mac_bytes(tables.get("lldp_chassis", {}).get(index))
        port = _text(tables.get("lldp_port_desc", {}).get(index))
        if not port:
            raw = tables.get("lldp_ports", {}).get(index)
            port = (
                _mac_bytes(raw)
                if tables.get("lldp_port_type", {}).get(index) == 3  # macAddress
                else _text(raw)
            )
        name = _text(tables.get("lldp_names", {}).get(index)) or mac or "?"
        label = f"{name} ({port})" if port else name
        found.setdefault(if_index, []).append((label, mac))
    return found


def build_data(
    *,
    host: str | None,
    system: dict[str, Any],
    bridge_mac: Any = None,
    **tables: dict[str, Any],
) -> DeviceData:
    """Vendor-neutral switch data from the raw SNMP tables."""
    names = tables.get("names", {})
    types = tables.get("types", {})
    admin = tables.get("admin", {})
    oper = tables.get("oper", {})
    speeds = tables.get("speeds", {})
    to_if = {str(k): str(v) for k, v in tables.get("bridge_ports", {}).items()}
    status = tables.get("fdb_status", {})
    macs_per_if: dict[str, list[str]] = {}
    for index, bridge_port in tables.get("fdb", {}).items():
        # 0 = learned, but on no port (the switch itself)
        if not bridge_port or status.get(index) in FDB_SKIP:
            continue
        mac = _mac_from_index(index)
        if not mac or not _unicast(mac):
            continue
        if_index = to_if.get(str(bridge_port), str(bridge_port))
        if mac not in macs_per_if.setdefault(if_index, []):
            macs_per_if[if_index].append(mac)
    neighbors = _lldp_neighbors(tables, to_if)
    for if_index, found in neighbors.items():
        for _, mac in found:
            if mac and mac not in macs_per_if.setdefault(if_index, []):
                macs_per_if[if_index].append(mac)
    # Physical ports: ethernet interfaces, else every bridge port.
    if_indexes = [i for i, t in types.items() if t in ETHERNET_TYPES] or list(
        dict.fromkeys(to_if.values())
    )
    ports = []
    for if_index in sorted(if_indexes, key=lambda i: int(i) if i.isdigit() else 0):
        up = oper.get(if_index) == 1
        ports.append(
            PortInfo(
                port=_text(names.get(if_index)) or if_index,
                enabled=admin.get(if_index, 1) == 1,
                link_up=up,
                speed=_speed(speeds.get(if_index)) if up else None,
                macs=sorted(macs_per_if.get(if_index, [])),
                neighbors=[label for label, _ in neighbors.get(if_index, [])],
            )
        )
    descr = _text(system.get(SYS_DESCR))
    return DeviceData(
        kind=KIND_SWITCH,
        name=_text(system.get(SYS_NAME)) or host or "Switch",
        host=host,
        manufacturer=vendor(system.get(SYS_OBJECT_ID)),
        model=descr.splitlines()[0][:80] if descr else None,
        mac=_mac_bytes(bridge_mac),
        own_macs=[
            mac
            for raw in tables.get("own_macs", {}).values()
            if (mac := _mac_bytes(raw)) and mac != "00:00:00:00:00:00"
        ],
        ports=ports,
    )
