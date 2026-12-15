"""Constants for HomeCMDB."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "homecmdb"

STORAGE_KEY: Final = f"{DOMAIN}.inventory"
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 30  # seconds; batches writes (storage profiles come later)
REBUILD_COOLDOWN: Final = 10  # seconds; batches registry bursts (startup, reloads)

CONF_EXCLUDED_INTEGRATIONS: Final = "excluded_integrations"
CONF_ROUTER: Final = "router"
CONF_ADAPTER: Final = "adapter"
ADAPTER_NONE: Final = "none"
ROUTER_SCAN_INTERVAL: Final = 60  # seconds

SOURCE_HA: Final = "home_assistant"
SOURCE_MANUAL: Final = "manual"
SOURCE_ROUTER: Final = "router"
SOURCE_WIFI: Final = "wifi"
WIFI_SCAN_INTERVAL: Final = 60  # seconds; reads HA states, no network traffic

# CI classes (layered model: hardware, platforms, software, services).
CLASS_HARDWARE: Final = "hardware"
CLASS_NETWORK_DEVICE: Final = "network_device"
CLASS_IOT_DEVICE: Final = "iot_device"
CLASS_MEDIA_DEVICE: Final = "media_device"
CLASS_CLIENT: Final = "client"
CLASS_HYPERVISOR: Final = "hypervisor"
CLASS_VIRTUAL_MACHINE: Final = "virtual_machine"
CLASS_OPERATING_SYSTEM: Final = "operating_system"
CLASS_APPLICATION: Final = "application"
CLASS_SERVICE: Final = "service"
CLASS_UNKNOWN: Final = "unknown"  # seen on the network, not yet classified

# Relationship types.
REL_CONNECTED_TO: Final = "connected_to"
REL_RUNS_ON: Final = "runs_on"

# Integration domain -> CI class. Only a starting point; users can override
# per CI, and unknown integrations fall back to entity-based heuristics.
INTEGRATION_CLASS_MAP: Final[dict[str, str]] = {
    # Routers, switches, access points, mesh wifi
    "opnsense": CLASS_NETWORK_DEVICE,
    "pfsense": CLASS_NETWORK_DEVICE,
    "unifi": CLASS_NETWORK_DEVICE,
    "tplink_deco": CLASS_NETWORK_DEVICE,
    "tplink_omada": CLASS_NETWORK_DEVICE,
    "fritz": CLASS_NETWORK_DEVICE,
    "mikrotik": CLASS_NETWORK_DEVICE,
    "openwrt": CLASS_NETWORK_DEVICE,
    "luci": CLASS_NETWORK_DEVICE,
    "asuswrt": CLASS_NETWORK_DEVICE,
    "netgear": CLASS_NETWORK_DEVICE,
    "snmp": CLASS_NETWORK_DEVICE,
    # Smart-home devices and hubs
    "zha": CLASS_IOT_DEVICE,
    "mqtt": CLASS_IOT_DEVICE,
    "hue": CLASS_IOT_DEVICE,
    "tuya": CLASS_IOT_DEVICE,
    "tuya_local": CLASS_IOT_DEVICE,
    "localtuya": CLASS_IOT_DEVICE,
    "smartthings": CLASS_IOT_DEVICE,
    "esphome": CLASS_IOT_DEVICE,
    "shelly": CLASS_IOT_DEVICE,
    "matter": CLASS_IOT_DEVICE,
    "homekit_controller": CLASS_IOT_DEVICE,
    "tasmota": CLASS_IOT_DEVICE,
    "zwave_js": CLASS_IOT_DEVICE,
    # Phones, tablets, computers
    "mobile_app": CLASS_CLIENT,
    # Media
    "cast": CLASS_MEDIA_DEVICE,
    "sonos": CLASS_MEDIA_DEVICE,
    "dlna_dmr": CLASS_MEDIA_DEVICE,
    "samsungtv": CLASS_MEDIA_DEVICE,
    "webostv": CLASS_MEDIA_DEVICE,
    "apple_tv": CLASS_MEDIA_DEVICE,
    "androidtv_remote": CLASS_MEDIA_DEVICE,
    # Virtualisation
    "proxmoxve": CLASS_VIRTUAL_MACHINE,
    "portainer": CLASS_APPLICATION,
}

# Supervisor ("hassio") device identifiers that are not apps.
HASSIO_SPECIAL: Final[dict[str, str]] = {
    "core": CLASS_APPLICATION,
    "supervisor": CLASS_APPLICATION,
    "OS": CLASS_OPERATING_SYSTEM,
    "host": CLASS_HARDWARE,
}
