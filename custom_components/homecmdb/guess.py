"""Guess a CI class from generic hints: hostname, MAC vendor, model, MAC type.

Only used when nothing better is known: a device that only the router or
the wifi system sees, or a Home Assistant device that no integration rule
classified. The rules are generic word lists (no names or addresses of one
network). A manual class always wins, and the reason of a guess is kept so
the panel can show why.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .const import (
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_NETWORK_DEVICE,
)


@dataclass(frozen=True, slots=True)
class Guess:
    """A guessed class and why."""

    ci_class: str
    reason: str  # hostname / vendor / model / random_mac


# Words in a hostname or model, matched as whole tokens or token prefixes.
# Order matters: the first matching rule wins.
_NAME_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        CLASS_MEDIA_DEVICE,
        (
            "tv",
            "smarttv",
            "bravia",
            "tizen",
            "webos",
            "chromecast",
            "googletv",
            "appletv",
            "firetv",
            "firestick",
            "fire-tv",
            "roku",
            "shield",
            "sonos",
            "denon",
            "marantz",
            "yamaha",
            "heos",
            "bluesound",
            "soundbar",
            "playstation",
            "ps4",
            "ps5",
            "xbox",
            "nintendo",
            "switch-console",
            "kodi",
            "libreelec",
            "plex",
            "receiver",
            "googlehome",
            "google-home",
            "nest-audio",
            "nest-hub",
            "homepod",
            "echo",
            "amazon-echo",
        ),
    ),
    (
        CLASS_CLIENT,
        (
            "iphone",
            "ipad",
            "ipod",
            "android",
            "galaxy",
            "pixel",
            "oneplus",
            "redmi",
            "xiaomi-phone",
            "huawei-phone",
            "phone",
            "telefoon",
            "tablet",
            "watch",
            "applewatch",
            "macbook",
            "imac",
            "mac-mini",
            "macmini",
            "laptop",
            "notebook",
            "desktop",
            "thinkpad",
            "surface",
            "chromebook",
            "pc",
            "windows",
            "win10",
            "win11",
            "kindle",
            "ebook",
            "kobo",
        ),
    ),
    (
        CLASS_IOT_DEVICE,
        (
            "esp",
            "esp32",
            "esp8266",
            "espressif",
            "tasmota",
            "shelly",
            "sonoff",
            "tuya",
            "smartlife",
            "wled",
            "openbeken",
            "obk",
            "tapo",
            "kasa",
            "meross",
            "wiz",
            "yeelight",
            "nanoleaf",
            "lifx",
            "hue",
            "dyson",
            "roborock",
            "roomba",
            "rockrobo",
            "vacuum",
            "doorbell",
            "ring",
            "camera",
            "cam",
            "ipcam",
            "thermostat",
            "toon",
            "tado",
            "netatmo",
            "plug",
            "bulb",
            "lamp",
            "light",
            "sensor",
            "airpurifier",
            "humidifier",
            "p1",
            "homewizard",
            "envoy",
            "solar",
            "inverter",
            "growatt",
            "solaredge",
            "wallbox",
            "alarm",
            "alarmpanel",
            "security",
            "siren",
            "smoke",
            "charger",
            "zigbee",
            "matter",
            "doorlock",
            "lock",
            "blind",
        ),
    ),
    (
        CLASS_NETWORK_DEVICE,
        (
            "router",
            "gateway",
            "ap",
            "accesspoint",
            "access-point",
            "switch",
            "deco",
            "unifi",
            "uap",
            "usw",
            "eap",
            "omada",
            "mesh",
            "repeater",
            "extender",
            "fritzbox",
            "fritz",
            "mikrotik",
            "opnsense",
            "pfsense",
            "openwrt",
            "orbi",
            "velop",
            "eero",
            "modem",
            "ont",
        ),
    ),
    (
        CLASS_HARDWARE,
        (
            "printer",
            "laserjet",
            "officejet",
            "deskjet",
            "epson",
            "brother",
            "canon",
            "nas",
            "diskstation",
            "synology",
            "qnap",
            "omv",
            "openmediavault",
            "truenas",
            "unraid",
            "server",
            "raspberrypi",
            "raspberry",
            "pi",
            "nuc",
            "proxmox",
            "pve",
        ),
    ),
)

# Words in the vendor name that the MAC address (OUI) belongs to. Only
# vendors that make (almost) one kind of device; Apple, Samsung, Google,
# Amazon and the like make several kinds and are left to the other hints.
_VENDOR_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        CLASS_IOT_DEVICE,
        (
            "espressif",
            "tuya",
            "shelly",
            "allterco",
            "itead",
            "sonoff",
            "signify",
            "philips lighting",
            "lifx",
            "nanoleaf",
            "yeelight",
            "beijing xiaomi electronics",
            "xiaomi communications iot",
            "chongqing fugui",
            "hui zhou gaoshengda",
            "azurewave",
            "realtek iot",
            "tado",
            "netatmo",
            "ecobee",
            "ring llc",
            "wyze",
            "eufy",
            "anker",
            "roborock",
            "irobot",
            "dyson",
            "homewizard",
            "meross",
            "broadlink",
            "seeed",
            "ge security",
            "interlogix",
            "ajax systems",
            "honeywell security",
            "visonic",
            "risco",
            "paradox",
            "verisure",
            "silicon laboratories",
            "nordic semiconductor",
        ),
    ),
    (
        CLASS_MEDIA_DEVICE,
        (
            "sonos",
            "roku",
            "denon",
            "d&m holdings",
            "yamaha",
            "bose",
            "harman",
            "lg electronics",
            "vizio",
            "tcl",
            "hisense",
            "sony",
            "nvidia",
            "nintendo",
            "bluesound",
            "lenbrook",
        ),
    ),
    (
        CLASS_NETWORK_DEVICE,
        (
            "ubiquiti",
            "mikrotik",
            "routerboard",
            "netgear",
            "zyxel",
            "draytek",
            "avm",
            "cisco",
            "juniper",
            "aruba",
            "ruckus",
            "eero",
            "cambium",
        ),
    ),
    (
        CLASS_HARDWARE,
        (
            "raspberry pi",
            "synology",
            "qnap",
            "hewlett packard",
            "hp inc",
            "seiko epson",
            "brother industries",
            "canon",
            "kyocera",
            "lexmark",
            "super micro",
            "supermicro",
            "intel corporate",
            "asrock",
            "gigabyte",
        ),
    ),
    (CLASS_CLIENT, ("oneplus", "fairphone", "motorola mobility", "garmin")),
)

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _tokens(text: str) -> list[str]:
    text = text.lower()
    # "Johns-iPhone", "Galaxy-S23", "DESKTOP-AB12CD": split on separators and
    # on letter/digit boundaries so "ps5" stays one token but "s23" does not
    # glue to its prefix.
    return [t for t in _TOKEN_SPLIT.split(text) if t]


def _match_words(text: str | None, words: tuple[str, ...]) -> bool:
    if not text:
        return False
    lowered = text.lower()
    tokens = _tokens(lowered)
    joined = "".join(tokens)
    for word in words:
        if "-" in word or " " in word:
            if word in lowered:
                return True
            continue
        for token in tokens:
            # Whole token, or a prefix followed by digits ("esp32abc" ->
            # "esp", "iphone15" -> "iphone", "tv2" -> "tv").
            if token == word or (
                token.startswith(word)
                and len(word) >= 3
                and (len(token) == len(word) or not token[len(word)].isalpha())
            ):
                return True
            if len(word) >= 5 and token.startswith(word):
                return True  # "iphonevanjan" style concatenations
        if len(word) >= 5 and word in joined:
            return True
    return False


def is_random_mac(mac: str | None) -> bool:
    """A locally administered ("private", randomised) MAC address."""
    if not mac or len(mac) < 2:
        return False
    try:
        return bool(int(mac[1], 16) & 2)
    except ValueError:
        return False


# Host names that many devices share (defaults); never proof of one device.
GENERIC_HOSTNAMES = frozenset(
    {
        "android",
        "client",
        "device",
        "dhcp",
        "esp",
        "esp32",
        "esp8266",
        "espressif",
        "galaxy",
        "host",
        "ipad",
        "iphone",
        "laptop",
        "linux",
        "localhost",
        "phone",
        "unknown",
        "watch",
        "wlan0",
    }
)


def host_key(hostname: str | None) -> str | None:
    """A host name that names one device (lower case, no domain), or None.

    Too short, generic ("iPhone", "android", "localhost") or just a MAC or IP
    in disguise is no proof that two addresses belong to one device.
    """
    if not hostname:
        return None
    key = hostname.strip().lower().rstrip(".").split(".", 1)[0]
    if key in ("", "*") or len(key) < 4 or key in GENERIC_HOSTNAMES:
        return None
    if re.fullmatch(r"[0-9a-f]{12}|[0-9a-f]{2}([-:_][0-9a-f]{2}){5}|[0-9-]+", key):
        return None
    return key


def guess_class(
    *,
    hostname: str | None = None,
    vendor: str | None = None,
    model: str | None = None,
    mac: str | None = None,
) -> Guess | None:
    """Best generic guess of a CI class, or None when there is no hint."""
    for text, reason in ((hostname, "hostname"), (model, "model")):
        for ci_class, words in _NAME_RULES:
            if _match_words(text, words):
                return Guess(ci_class, reason)
    if vendor:
        lowered = vendor.lower()
        for ci_class, words in _VENDOR_RULES:
            if any(word in lowered for word in words):
                return Guess(ci_class, "vendor")
    # Phones, tablets and watches use a private (random) MAC per network by
    # default; fixed devices almost never do.
    if is_random_mac(mac):
        return Guess(CLASS_CLIENT, "random_mac")
    return None
