"""Software that Home Assistant talks to over the network, and its machine.

Integrations such as Kodi, Plex or AdGuard make a Home Assistant device for
a program, not for the box it runs on. That device has no MAC address, so it
never meets the network record of the machine (the router's view). Here such
a device becomes an application that "runs on" the machine at the address it
was set up with: an existing CI with that IP address or host name, or else a
generated hardware CI for the address.

Generic: an integration counts as software when its manifest says
``"integration_type": "service"``, or when the device's manufacturer is the
integration itself (e.g. manufacturer "Kodi" from the Kodi integration).
"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlparse

from .const import (
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_CLIENT,
    CLASS_HARDWARE,
    CLASS_IOT_DEVICE,
    CLASS_MEDIA_DEVICE,
    CLASS_SERVICE,
    CLASS_UNKNOWN,
)
from .models import ConfigurationItem

# Config entry fields that hold the address an integration connects to.
HOST_KEYS = ("host", "ip_address", "ip", "address", "server", "url", "base_url")
# Classes HA's rules give a program's device that are really about hardware.
DEVICE_CLASSES = {
    CLASS_HARDWARE,
    CLASS_MEDIA_DEVICE,
    CLASS_IOT_DEVICE,
    CLASS_CLIENT,
    CLASS_UNKNOWN,
}
# What a program cannot run on.
NOT_A_HOST = {CLASS_APPLICATION, CLASS_SERVICE, CLASS_BUSINESS_SERVICE}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
LOCAL_SUFFIXES = (
    ".lan",
    ".local",
    ".home",
    ".internal",
    ".home.arpa",
    ".localdomain",
    ".fritz.box",
)


def host_of(value: Any) -> str | None:
    """The host name or IP address in a config value (address or URL)."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if "://" in value:
        try:
            host = urlparse(value).hostname
        except ValueError:
            return None
    else:
        host = value
        if host.count(":") == 1:  # "host:port"
            host = host.split(":", 1)[0]
        host = host.strip("[]").split("/", 1)[0]
    return host.lower().rstrip(".") or None


def entry_host(data: dict[str, Any]) -> str | None:
    """The address a config entry connects to, if it has one."""
    for key in HOST_KEYS:
        if host := host_of(data.get(key)):
            return host
    return None


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_local(host: str) -> bool:
    """An address in the home network (not a cloud service)."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(LOCAL_SUFFIXES)
    return ip.is_private and not ip.is_loopback


def short_name(host: str | None) -> str:
    return (host or "").lower().split(".")[0]


def is_software(
    integrations: list[str],
    manufacturer: str | None,
    integration_types: dict[str, str | None],
    integration_names: dict[str, str | None],
) -> bool:
    """Whether a device stands for a program rather than a machine."""
    maker = _norm(manufacturer)
    for domain in integrations:
        if integration_types.get(domain) == "service":
            return True
        if maker and maker in (_norm(integration_names.get(domain)), _norm(domain)):
            return True
    return False


def _norm(value: str | None) -> str:
    return "".join(ch for ch in (value or "").lower() if ch.isalnum())


def find_host(
    host: str, cis: dict[str, ConfigurationItem], exclude: str
) -> ConfigurationItem | None:
    """The one CI at this address: by IP address, else by host name."""
    candidates = [
        ci
        for ci in cis.values()
        if ci.ci_id != exclude and ci.ci_class not in NOT_A_HOST and not ci.disabled
    ]
    if is_ip(host):
        found = [ci for ci in candidates if host in ci.ip_addresses]
    else:
        short = short_name(host)
        found = [
            ci for ci in candidates if ci.hostname and short_name(ci.hostname) == short
        ]
    if len(found) > 1:
        # Prefer what the network sees (a box with a MAC) over HA devices
        # that only mention the address.
        on_net = [ci for ci in found if any(i.kind == "mac" for i in ci.interfaces)]
        found = on_net or found
    return found[0] if len(found) == 1 else None
