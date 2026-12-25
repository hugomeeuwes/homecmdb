"""Clearer display names for items.

Integrations, routers and mesh systems name a device after what they happen
to know: its MAC address, a serial number, the network interface it asked an
address with, or a made-up "device_1A2B". Another source often knows better.

Two outcomes, and nothing else about an item changes:

* The name is replaced when the better one is a fact: another source of the
  same item has a real name, the name repeats an identifier that has its own
  field (serial number, MAC, address), or it only holds an identifier while
  the make and model are known. ``original_name`` keeps what the source said.
* Otherwise the better name is only a guess, and becomes ``name_suggestion``
  for the user to accept or turn down.

A name set by the user (in HomeCMDB or in Home Assistant) is never touched.

This runs last, so everything that compares names (merging, "runs on", ...)
still sees what the sources said. Generic: only patterns and the item's own
fields are used, never particular names.
"""

from __future__ import annotations

import ipaddress
import re
from collections import Counter
from collections.abc import Iterable

from .const import (
    CLASS_APPLICATION,
    CLASS_BUSINESS_SERVICE,
    CLASS_SERVICE,
    SOURCE_CONNECTION,
    SOURCE_MANUAL,
    SOURCE_ROUTER,
)
from .guess import is_random_mac
from .models import ConfigurationItem

CLEAR = 0  # a real name, as far as can be told
CODE = 1  # an identifier or product code: tells devices apart, says little
MEANINGLESS = 2  # an address, or a word that every device may use

# Names of network interfaces and placeholders that devices send as host name.
_INTERFACE = re.compile(
    r"(?:(?:wlan|lwip|eth|en|br|wl|hci|usb|bond)\d+|wlp\w+|enp\w+|localhost"
    r"|unknown|none|null|n/?a|\W+)",
    re.IGNORECASE,
)
_MAC = re.compile(r"[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}|[0-9a-f]{12}", re.IGNORECASE)
# "device_1A2B", "phone-0ccb12": one or more words and a hexadecimal tail.
_HEX_TAIL = re.compile(r"[^\W\d_][\w ]*?[-_]([0-9a-f]{4,12})", re.IGNORECASE)
# "AB-C1234", "P123456/789": capitals and digits, without spaces.
_PRODUCT_CODE = re.compile(r"(?=.*\d)(?=.*[A-Z])[A-Z0-9][A-Z0-9/_.+-]{3,}")
# A word for the kind of device only: "Gateway", "Hub".
_KIND_ONLY = re.compile(
    r"(?:smart ?home )?(?:gateway|hub|bridge|controller|router|repeater|base station)",
    re.IGNORECASE,
)
# What people call the home itself, besides its name in Home Assistant.
_HOME = {"home", "my home", "thuis", "mijn huis", "zuhause", "maison", "casa"}
# A serial number or asset tag as host name: "12AB345678", "nb-1cd23456e7".
_SERIAL = re.compile(
    r"(?:[a-z]+[-_])?(?=(?:[a-z]*\d){6})(?=\d*[a-z])[0-9a-z]{8,}", re.IGNORECASE
)
# Makers of the network cards in computers, not of whole devices.
_COMPUTER_CARDS = ("intel corp", "azurewave", "liteon", "lite-on", "realtek")
_FQDN = re.compile(r"(?:[a-z0-9_-]+\.)+[a-z][a-z0-9-]+", re.IGNORECASE)
_VAGUE_MODEL = re.compile(r"generic|unsupported|unknown|standard|@", re.IGNORECASE)
# Legal forms and trade words at the end of a MAC vendor's name.
_COMPANY_END = re.compile(
    r"[\s,.]+(?:inc|incorporated|corp|corporate|corporation|co|ltd|limited|llc"
    r"|gmbh|ag|b\.?v|n\.?v|s\.?a|s\.?r\.?l|trading|company)\.?$",
    re.IGNORECASE,
)


def _digits(value: str) -> str:
    return re.sub(r"[^0-9a-z]", "", value.lower())


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _macs(ci: ConfigurationItem) -> list[str]:
    return [i.address.lower() for i in ci.interfaces if i.kind == "mac"]


def _own_mac_tail(ci: ConfigurationItem, value: str, least: int = 4) -> bool:
    tail = _digits(value)
    return len(tail) >= least and any(_digits(m).endswith(tail) for m in _macs(ci))


def _own_id(ci: ConfigurationItem, value: str) -> bool:
    """Whether a value repeats (part of) an identifier with its own field."""
    value = value.strip()
    if _is_ip(value) or _MAC.fullmatch(value):
        return True
    if _own_mac_tail(ci, value, 6):
        return True
    short, serial = _digits(value), _digits(ci.serial_number or "")
    return (
        len(short) >= 6
        and any(c.isdigit() for c in short)
        and (serial.startswith(short) or serial.endswith(short))
    )


def rate(ci: ConfigurationItem, name: str) -> int:
    """How little a name says about this item (CLEAR is best)."""
    name = name.strip()
    if (
        not name
        or name == ci.ci_id
        or _is_ip(name)
        or _MAC.fullmatch(name)
        or _INTERFACE.fullmatch(name)
    ):
        return MEANINGLESS
    if tail := _HEX_TAIL.fullmatch(name):
        # Without a match on the item's own MAC only the made-up form with
        # four capitals counts: "front-door" or "lamp-2024" are real names.
        made_up = re.fullmatch(r"[0-9A-F]{4}", tail[1]) and re.search("[A-F]", tail[1])
        if _own_mac_tail(ci, tail[1]) or made_up:
            return CODE
    if ci.sources.get("name") == SOURCE_ROUTER and _SERIAL.fullmatch(name):
        return CODE
    if _PRODUCT_CODE.fullmatch(name):
        models = {_digits(m.model or "") for m in ci.members} | {
            _digits(ci.model or "")
        }
        if _digits(name) in models or sum(c.isdigit() for c in name) >= 5:
            return CODE
    return CLEAR


def _describes(model: str | None) -> bool:
    """A model that reads like a name ("Pro 3 meter"), not a code."""
    return bool(
        model
        and not _VAGUE_MODEL.search(model)
        and re.search(r"[a-z]", model)
        and len(re.findall(r"[^\W\d_]{2,}", model)) >= 2
    )


def short_vendor(vendor: str) -> str:
    """The brand in a manufacturer: "BRIGHT TOOLS CO.,LTD" is "Bright Tools"."""
    name = re.sub(r"\s*\([^)]*\)", "", vendor).strip()
    while (shorter := _COMPANY_END.sub("", name).strip(" ,.")) and shorter != name:
        name = shorter
    return " ".join(
        w.capitalize() if w.isalpha() and w.isupper() and len(w) > 4 else w
        for w in name.split()
    )


def product_name(manufacturer: str | None, model: str | None) -> str | None:
    """Make and model, without naming the make twice."""
    if not model or _VAGUE_MODEL.search(model):
        return None
    brand = short_vendor(manufacturer or "")
    if not brand or _digits(model).startswith(_digits(brand.split()[0])):
        return model
    return f"{brand} {model}"


def disk_name(vendor: str | None, model: str | None) -> str:
    """Make and model of a disk; "ATA" and "unknown" are not a make."""
    model = " ".join((model or "").replace("_", " ").split())
    vendor = (vendor or "").strip()
    if vendor.lower() in ("ata", "unknown", "nvme", "scsi", "usb") and model:
        vendor = ""
    if vendor and model.lower().startswith(vendor.lower()):
        vendor = ""
    return f"{vendor} {model}".strip()


def _without_id(ci: ConfigurationItem, name: str) -> str:
    """The name without an identifier or address at its end, if it has one."""
    if ci.sources.get("name") == SOURCE_ROUTER:
        return name  # known by little else than this
    if match := re.fullmatch(r"(.+?)\s*\(([^()]+)\)", name):
        base, tail = match.groups()
        found = _own_id(ci, tail) or bool(_FQDN.fullmatch(tail.strip()))
    elif " " in name:
        base, tail = name.rsplit(" ", 1)
        found = _own_id(ci, tail)
    else:
        return name
    base = base.strip(" -_")
    return base if found and rate(ci, base) == CLEAR else name


def _locked(ci: ConfigurationItem) -> bool:
    return ci.manual or ci.name_by_user or ci.sources.get("name") == SOURCE_MANUAL


def _vendor_name(ci: ConfigurationItem, mac: str) -> str:
    return f"{short_vendor(ci.manufacturer or '')} {mac[-8:]}"


def _is_service(ci: ConfigurationItem) -> bool:
    return ci.ci_class in (CLASS_SERVICE, CLASS_BUSINESS_SERVICE, CLASS_APPLICATION)


def _best(
    ci: ConfigurationItem, places: set[str], homes: set[str], single: bool
) -> str:
    """The clearest name that the sources of this item know.

    ``places`` are names of areas and floors, ``homes`` of the whole home;
    ``single``: no other item has this make and model.
    """
    name = ci.name
    macs = _macs(ci)
    if macs and name.casefold() == f"{ci.manufacturer} {macs[0]}".casefold():
        return _vendor_name(ci, macs[0])
    rating = rate(ci, name)
    product = product_name(None if _describes(ci.model) else ci.manufacturer, ci.model)
    if rating == CLEAR:
        if _is_service(ci):
            return name
        # A hub is often called after the home: where it is, not what it is.
        if name.casefold() in homes and product:
            return f"{product} ({name})"
        if _KIND_ONLY.fullmatch(name) and ci.manufacturer:
            brand = re.sub(r" of \w+$", "", short_vendor(ci.manufacturer))
            return f"{brand} {name}"
        return name
    members = [m for m in ci.members if m.ha_device_id]
    # The names in Home Assistant were made for people, host names were not.
    network = [m.name for m in ci.members if not m.ha_device_id]
    network.append((ci.hostname or "").rstrip("."))
    for names in ([m.name for m in members], network):
        other = min(filter(None, names), key=lambda n: rate(ci, n), default=name)
        if rate(ci, other) < rating:
            name, rating = other, rate(ci, other)
            if name.casefold() in places | homes and product:
                return f"{product} ({name})"
        if rating == CLEAR:
            return name
        # Several sources, one of which put the name in the model field.
        if _digits(name) in {_digits(m.model or "") for m in members}:
            for member in members:
                if _describes(member.model):
                    return member.model or name
    tail = _HEX_TAIL.fullmatch(name)
    if tail and _own_mac_tail(ci, tail[1], 6) and _describes(ci.model):
        return f"{ci.model} {_digits(tail[1])[-6:].upper()}"
    from_router = ci.sources.get("name") == SOURCE_ROUTER
    if from_router and ci.manufacturer and macs:
        if rating == MEANINGLESS:
            return _vendor_name(ci, macs[0])
        if _SERIAL.fullmatch(name):
            computer = ci.manufacturer.lower().startswith(_COMPUTER_CARDS)
            kind = "Computer" if computer else short_vendor(ci.manufacturer)
            return f"{kind} ({name})"
    if rating == MEANINGLESS and single and not from_router:
        return product_name(ci.manufacturer, ci.model) or name
    return name


def _suggest(ci: ConfigurationItem) -> str | None:
    """A better name that may be wrong."""
    name = ci.name
    if rate(ci, name) != CLEAR:
        product = product_name(ci.manufacturer, ci.model)
        return product if product and _digits(product) != _digits(name) else None
    if ci.sources.get("name") == SOURCE_ROUTER and " " not in name:
        # A host name cannot hold spaces: "Tv-in-kitchen".
        words = [w for w in re.split(r"[-_]", name) if w]
        if len(words) >= 3 and sum(len(w) > 1 and w.isalpha() for w in words) >= 2:
            return " ".join(words)
    return None


def _related(a: ConfigurationItem, b: ConfigurationItem) -> bool:
    """Known by the same integration, or both only by HomeCMDB itself."""
    return bool(set(a.integrations) & set(b.integrations)) or not (
        a.integrations or b.integrations
    )


def improve_names(
    cis: dict[str, ConfigurationItem],
    places: Iterable[str] = (),
    home: str | None = None,
    *,
    dutch: bool = False,
) -> None:
    """Give items a clearer name, or suggest one (see the module text)."""
    known_places = {p.casefold() for p in places if p}
    homes = _HOME | ({home.casefold()} if home else set())
    products = Counter((ci.manufacturer, ci.model) for ci in cis.values())
    old = {ci_id: ci.name for ci_id, ci in cis.items()}
    free = [ci for ci in cis.values() if not _locked(ci)]

    # One product code for several devices, each with its name as the model.
    shared: dict[tuple[str, tuple[str, ...]], list[ConfigurationItem]] = {}
    for ci in free:
        if _PRODUCT_CODE.fullmatch(ci.name):
            shared.setdefault((ci.name, tuple(ci.integrations)), []).append(ci)
    for group in shared.values():
        models = {ci.model or "" for ci in group}
        if len(models) == len(group) > 1 and all(
            " " in m and re.search(r"[a-z]", m) and not _VAGUE_MODEL.search(m)
            for m in models
        ):
            for ci in group:
                ci.name = ci.model or ci.name

    for ci in free:
        single = products[ci.manufacturer, ci.model] == 1
        ci.name = ci.name.rstrip(".") or ci.name
        ci.name = _best(ci, known_places, homes, single).rstrip(".") or ci.name

    # Network clients that say nothing but their MAC, or all say the same.
    hosts = Counter(
        ci.name for ci in cis.values() if ci.sources.get("name") == SOURCE_ROUTER
    )
    for ci in free:
        if ci.sources.get("name") != SOURCE_ROUTER or not (macs := _macs(ci)):
            continue
        if ci.name.lower() == macs[0] and is_random_mac(macs[0]):
            ci.name = f"{'Privé-MAC' if dutch else 'Private MAC'} {macs[0][-8:]}"
        elif hosts[ci.name] > 1:
            ci.name = f"{ci.name} {macs[0][-8:]}"

    # Drop identifiers that only repeat a field, unless they tell apart.
    base = {ci_id: _without_id(ci, ci.name) for ci_id, ci in cis.items()}
    same = {}
    for ci_id, name in base.items():
        same.setdefault(name.casefold(), []).append(ci_id)
    for ci in free:
        others = same[base[ci.ci_id].casefold()]
        if not any(o != ci.ci_id and _related(ci, cis[o]) for o in others):
            ci.name = base[ci.ci_id]

    # Parts that a connection named after their machine: "Share (<machine>)".
    renamed = {
        name: {cis[i].name for i, n in old.items() if n == name}
        for name in {n for i, n in old.items() if cis[i].name != n}
    }
    for ci in free:
        if ci.sources.get("name") != SOURCE_CONNECTION:
            continue
        for before, after in renamed.items():
            if len(after) == 1 and re.search(rf"[(\s]{re.escape(before)}\)$", ci.name):
                ci.name = f"{ci.name[: -len(before) - 1]}{next(iter(after))})"
                break

    taken = Counter(ci.name.casefold() for ci in cis.values())
    better = {i: _suggest(ci) for i, ci in cis.items()}
    wanted = Counter(name.casefold() for name in better.values() if name)
    for ci in cis.values():
        if ci.name != old[ci.ci_id]:
            ci.original_name = ci.original_name or old[ci.ci_id]
        ci.name_suggestion = None
        if not (_locked(ci) or ci.stale or ci.disabled):
            name = better[ci.ci_id]
            if name and taken[name.casefold()]:
                name = None
            code = rate(ci, ci.name) != CLEAR
            if name and code and wanted[name.casefold()] > 1:  # keep them apart
                name = f"{name} {_digits(ci.name)[-4:].upper()}"
            if name and not taken[name.casefold()]:
                ci.name_suggestion = name
