"""Constants for HomeCMDB."""

from __future__ import annotations

from typing import Any, Final

DOMAIN: Final = "homecmdb"

STORAGE_KEY: Final = f"{DOMAIN}.inventory"
STORAGE_VERSION: Final = 1
SAVE_DELAY: Final = 30  # seconds; batches writes (storage profiles come later)
REBUILD_COOLDOWN: Final = 10  # seconds; batches registry bursts (startup, reloads)

CONF_EXCLUDED_INTEGRATIONS: Final = "excluded_integrations"
CONF_ROUTER: Final = "router"
CONF_ADAPTER: Final = "adapter"
ADAPTER_NONE: Final = "none"
# Other devices HomeCMDB may log in on (Proxmox VE, switches, ...).
CONF_CONNECTIONS: Final = "connections"

SOURCE_HA: Final = "home_assistant"
SOURCE_MANUAL: Final = "manual"
SOURCE_ROUTER: Final = "router"
SOURCE_WIFI: Final = "wifi"
SOURCE_MESH: Final = "zigbee_mesh"
SOURCE_GUESS: Final = "guess"  # generic hints: vendor, hostname, MAC type
SOURCE_CONNECTION: Final = "connection"  # a device HomeCMDB logs in on
SOURCE_ENERGY: Final = "energy"  # derived from energy equipment (energy.py)

# How often HomeCMDB looks by itself (seconds; 0 = only with "Scan now").
CONF_DISCOVERY_INTERVAL: Final = "discovery_interval"  # router poll + wifi
CONF_CHECK_INTERVAL: Final = "check_interval"  # problem rules
INTERVAL_CHOICES: Final = (0, 60, 300, 900, 1800, 3600, 21600, 86400)
DEFAULT_INTERVAL: Final = 300

# Clean-up of items that are gone (old phones with a new private MAC, ...).
CONF_STALE_DAYS: Final = "stale_days"  # 0 = never
CONF_STALE_ACTION: Final = "stale_action"
STALE_HIDE: Final = "hide"  # hidden in the panel, kept in the CMDB
STALE_REMOVE: Final = "remove"  # forgotten (only items without manual data)
STALE_DAY_CHOICES: Final = (0, 7, 14, 30, 60, 90, 180, 365)
DEFAULT_STALE_DAYS: Final = 30
# Items seen only briefly (one visit, a rotating private MAC) are hidden or
# forgotten sooner: after this many days (0 = like other items).
CONF_TRANSIENT_DAYS: Final = "transient_days"
TRANSIENT_DAY_CHOICES: Final = (0, 1, 2, 3, 7)
DEFAULT_TRANSIENT_DAYS: Final = 1
#: Seen for less than this from first to last sighting = seen only briefly.
TRANSIENT_SPAN_HOURS: Final = 24
# A private MAC that was in use for longer is kept as long as it was in use
# (a phone keeps one address per wifi network), but at most this many days.
PRIVATE_MAC_KEEP_DAYS: Final = 7
# Follow a device that changes its private (random) MAC address: same host
# name + both MACs locally administered = the same device.
CONF_FOLLOW_RANDOM_MAC: Final = "follow_random_mac"

# Optional modules (off by default: they use the internet).
CONF_CVE_ENABLED: Final = "cve_enabled"
CONF_NVD_API_KEY: Final = "nvd_api_key"
# Modules that can be switched off (all on by default, except CVE).
CONF_WIFI_ENABLED: Final = "wifi_enabled"
CONF_MESH_ENABLED: Final = "mesh_enabled"
# Energy equipment: smart meter, P1 reader, solar, battery, EV charger.
CONF_ENERGY_ENABLED: Final = "energy_enabled"
CONF_PROBLEMS_ENABLED: Final = "problems_enabled"
CONF_PROBLEM_EVENTS: Final = "problem_events"
# IP overview per subnet, and TLS certificate watch (both local only).
CONF_IPAM_ENABLED: Final = "ipam_enabled"
CONF_API_ENABLED: Final = "api_enabled"
CONF_IPAM_SUBNETS: Final = "ipam_subnets"  # "192.168.0.0/23, 10.0.0.0/24"
CONF_CERTS_ENABLED: Final = "certs_enabled"
# Online look-ups (off by default): newer Docker images, end of support.
CONF_IMAGE_UPDATES_ENABLED: Final = "image_updates_enabled"
CONF_EOL_ENABLED: Final = "eol_enabled"
# Newest firmware per model on the manufacturer's download page.
CONF_FIRMWARE_LOOKUP_ENABLED: Final = "firmware_lookup_enabled"
# Port scan of little-known items by itself (off by default); the button of
# an item always works.
CONF_PORT_SCAN_ENABLED: Final = "port_scan_enabled"
CONF_CERT_DAYS: Final = "cert_days"  # warn this many days before expiry
DEFAULT_CERT_DAYS: Final = 30
CERT_DAY_CHOICES: Final = (7, 14, 21, 30, 60, 90)
# Problem rules (options step "rules").
CONF_RULES_DISABLED: Final = "rules_disabled"
CONF_OFFLINE_GRACE: Final = "offline_grace"  # minutes
CONF_CONFLICT_GRACE: Final = "conflict_grace"  # minutes
CONF_HISTORY_DAYS: Final = "history_days"  # 0 = keep no history
DEFAULT_OFFLINE_GRACE: Final = 15
# Sleepy devices (battery, Zigbee end devices) check in rarely: longer grace.
CONF_SLEEPY_GRACE: Final = "sleepy_grace"  # minutes
DEFAULT_SLEEPY_GRACE: Final = 720
DEFAULT_CONFLICT_GRACE: Final = 20
DEFAULT_HISTORY_DAYS: Final = 90
CONF_BATTERY_THRESHOLD: Final = "battery_threshold"  # percent
DEFAULT_BATTERY_THRESHOLD: Final = 20
BATTERY_THRESHOLD_CHOICES: Final = (5, 10, 15, 20, 25, 30, 40, 50)
# Warranty / end of life: a problem this many days before the date.
CONF_WARRANTY_DAYS: Final = "warranty_days"
DEFAULT_WARRANTY_DAYS: Final = 30
WARRANTY_DAY_CHOICES: Final = (7, 14, 30, 60, 90, 180)
GRACE_CHOICES: Final = (0, 5, 10, 15, 20, 30, 60, 120, 240, 720, 1440)
HISTORY_DAY_CHOICES: Final = (0, 7, 30, 90, 180, 365)
# Change history per CI (IP, MAC, firmware, room, relations...).
CONF_CHANGE_DAYS: Final = "change_days"  # 0 = keep no change history
DEFAULT_CHANGE_DAYS: Final = 180
# Back-up of all HomeCMDB data (options step "backup_report").
CONF_BACKUP_DAYS: Final = "backup_days"  # 0 = only by hand
CONF_BACKUP_KEEP: Final = "backup_keep"  # newest N back-ups are kept
CONF_BACKUP_DOCUMENTS: Final = "backup_documents"  # include manuals/invoices
DEFAULT_BACKUP_DAYS: Final = 7
DEFAULT_BACKUP_KEEP: Final = 8
BACKUP_DAY_CHOICES: Final = (0, 1, 7, 14, 30)
BACKUP_KEEP_CHOICES: Final = (2, 4, 8, 12, 26)
# Weekly report (panel, event, optional notification).
CONF_REPORT_ENABLED: Final = "report_enabled"
CONF_REPORT_DAY: Final = "report_day"  # 0 = Monday
CONF_REPORT_HOUR: Final = "report_hour"
CONF_REPORT_NOTIFY: Final = "report_notify"
DEFAULT_REPORT_DAY: Final = 0
DEFAULT_REPORT_HOUR: Final = 8

# CI classes (layered model: hardware, platforms, software, services).
CLASS_HARDWARE: Final = "hardware"
CLASS_NETWORK_DEVICE: Final = "network_device"
CLASS_IOT_DEVICE: Final = "iot_device"
CLASS_MEDIA_DEVICE: Final = "media_device"
CLASS_ENERGY_DEVICE: Final = "energy_device"  # meters, solar, batteries, chargers
CLASS_VEHICLE: Final = "vehicle"  # cars, motorcycles, e-bikes
CLASS_CLIENT: Final = "client"
CLASS_HYPERVISOR: Final = "hypervisor"
CLASS_VIRTUAL_MACHINE: Final = "virtual_machine"
CLASS_CONTAINER: Final = "container"
CLASS_FILE_SYSTEM: Final = "file_system"  # a partition, on a disk
CLASS_OPERATING_SYSTEM: Final = "operating_system"
CLASS_APPLICATION: Final = "application"
CLASS_SERVICE: Final = "service"
# Something the household uses (Photos, Internet, Heating), added by hand.
CLASS_BUSINESS_SERVICE: Final = "business_service"
CLASS_UNKNOWN: Final = "unknown"  # seen on the network, not yet classified
CI_CLASSES: Final = (
    CLASS_HARDWARE,
    CLASS_NETWORK_DEVICE,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_ENERGY_DEVICE,
    CLASS_VEHICLE,
    CLASS_CLIENT,
    CLASS_HYPERVISOR,
    CLASS_VIRTUAL_MACHINE,
    CLASS_CONTAINER,
    CLASS_FILE_SYSTEM,
    CLASS_OPERATING_SYSTEM,
    CLASS_APPLICATION,
    CLASS_SERVICE,
    CLASS_BUSINESS_SERVICE,
    CLASS_UNKNOWN,
)

# Relationship types.
REL_CONNECTED_TO: Final = "connected_to"
REL_RUNS_ON: Final = "runs_on"
REL_PART_OF: Final = "part_of"
REL_PASSTHROUGH: Final = "passthrough_to"  # e.g. a NIC passed through to a VM
REL_DEPENDS_ON: Final = "depends_on"
REL_READS: Final = "reads"  # e.g. a P1 reader reads the smart meter
# Types a user can add by hand in the panel.
MANUAL_REL_TYPES: Final = (
    REL_CONNECTED_TO,
    REL_RUNS_ON,
    REL_PART_OF,
    REL_PASSTHROUGH,
    REL_DEPENDS_ON,
    REL_READS,
)

# Integrations that only see a device on the network (presence, leases),
# not the device itself: being known through them does not mean "set up",
# and a device only they create is a client of the router, not a router.
TRACKER_INTEGRATIONS: Final = frozenset(
    {
        "tplink_deco",
        "opnsense",
        "unifi",
        "fritz",
        "nmap_tracker",
        "ping",
        "mikrotik",
        "asuswrt",
        "netgear",
        "keenetic_ndms2",
        "huawei_lte",
        "ruckus_unleashed",
        "vodafone_station",
        "ubus",
        "luci",
        "tplink_omada",
        "fing",
        "freebox",
        "devolo_home_network",
        "sky_hub",
        "swisscom",
        "meraki",
        "unifi_direct",
        "asusrouter",
        "pi_hole",
        "mobile_app",
    }
)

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
    "asusrouter": CLASS_NETWORK_DEVICE,
    "keenetic_ndms2": CLASS_NETWORK_DEVICE,
    "huawei_lte": CLASS_NETWORK_DEVICE,
    "ruckus_unleashed": CLASS_NETWORK_DEVICE,
    "vodafone_station": CLASS_NETWORK_DEVICE,
    "freebox": CLASS_NETWORK_DEVICE,
    "devolo_home_network": CLASS_NETWORK_DEVICE,
    "sky_hub": CLASS_NETWORK_DEVICE,
    "swisscom": CLASS_NETWORK_DEVICE,
    "ubus": CLASS_NETWORK_DEVICE,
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


def scan_interval(options: Any, key: str) -> int:
    """Seconds between automatic runs for an interval option; 0 = manual."""
    try:
        value = int(options.get(key, DEFAULT_INTERVAL))
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL
    return max(value, 0)


def stale_days(options: Any) -> int:
    """Days after which a gone item counts as stale; 0 = never."""
    try:
        return max(int(options.get(CONF_STALE_DAYS, DEFAULT_STALE_DAYS)), 0)
    except (TypeError, ValueError):
        return DEFAULT_STALE_DAYS


def transient_days(options: Any) -> int:
    """Days after which an item seen only briefly counts as stale; 0 = off."""
    try:
        return max(int(options.get(CONF_TRANSIENT_DAYS, DEFAULT_TRANSIENT_DAYS)), 0)
    except (TypeError, ValueError):
        return DEFAULT_TRANSIENT_DAYS
