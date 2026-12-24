"""Router adapters (``ADAPTERS``) and connection adapters for other devices
(``CONNECTION_ADAPTERS``). Register new adapters there."""

from __future__ import annotations

from .base import (
    CONF_VERIFY_SSL,
    AdapterAuthError,
    AdapterError,
    NetworkClient,
    NetworkSnapshot,
    RouterAdapter,
    RouterInfo,
    normalize_mac,
)
from .devices import DeviceAdapter, DeviceData
from .dns_servers import AdGuardHomeAdapter, TechnitiumAdapter
from .docker import DockerAdapter, PortainerAdapter
from .easy_smart import EasySmartSwitchAdapter
from .omv import OmvAdapter
from .openwrt import OpenWrtAdapter
from .opnsense import OPNsenseAdapter
from .pfsense import PfSenseAdapter
from .pihole import PiHoleAdapter
from .proxmox_api import ProxmoxApiAdapter
from .qnap import QnapAdapter
from .snmp_printer import SnmpPrinterAdapter
from .snmp_switch import SnmpSwitchAdapter
from .synology import SynologyAdapter
from .truenas import TrueNasAdapter
from .unraid import UnraidAdapter

ADAPTERS: dict[str, type[RouterAdapter]] = {
    OPNsenseAdapter.adapter_type: OPNsenseAdapter,
    OpenWrtAdapter.adapter_type: OpenWrtAdapter,
    PfSenseAdapter.adapter_type: PfSenseAdapter,
}

CONNECTION_ADAPTERS: dict[str, type[DeviceAdapter]] = {
    ProxmoxApiAdapter.adapter_type: ProxmoxApiAdapter,
    EasySmartSwitchAdapter.adapter_type: EasySmartSwitchAdapter,
    PiHoleAdapter.adapter_type: PiHoleAdapter,
    AdGuardHomeAdapter.adapter_type: AdGuardHomeAdapter,
    TechnitiumAdapter.adapter_type: TechnitiumAdapter,
    SnmpSwitchAdapter.adapter_type: SnmpSwitchAdapter,
    DockerAdapter.adapter_type: DockerAdapter,
    PortainerAdapter.adapter_type: PortainerAdapter,
    SnmpPrinterAdapter.adapter_type: SnmpPrinterAdapter,
    OmvAdapter.adapter_type: OmvAdapter,
    SynologyAdapter.adapter_type: SynologyAdapter,
    TrueNasAdapter.adapter_type: TrueNasAdapter,
    UnraidAdapter.adapter_type: UnraidAdapter,
    QnapAdapter.adapter_type: QnapAdapter,
}

__all__ = [
    "ADAPTERS",
    "CONF_VERIFY_SSL",
    "CONNECTION_ADAPTERS",
    "AdapterAuthError",
    "AdapterError",
    "DeviceAdapter",
    "DeviceData",
    "NetworkClient",
    "NetworkSnapshot",
    "RouterAdapter",
    "RouterInfo",
    "normalize_mac",
]
