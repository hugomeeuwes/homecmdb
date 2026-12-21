"""Reconciliation: decide which HA devices are the same physical device.

The same device often reaches Home Assistant through several integrations
(Cast and Android TV Remote, DLNA and SmartThings, Tuya and xtend_tuya, ...).
Each of them creates its own HA device. Reconciliation groups those devices
into one CI using identification rules:

* strong identifiers (MAC, UPnP UDN, Bluetooth/Zigbee address, serial number,
  a shared vendor device id) merge automatically;
* weaker signals only produce a suggestion: a Zigbee address made from a known
  MAC, the same vendor id behind a prefix, nearly the same MAC, the same model
  or the same or a similar name (duplicates.py adds suggestions that need
  network data);
* manual links always merge, manual splits always keep apart (also used for
  dismissed suggestions), so every automatic decision can be undone.

This module is pure logic on plain data, so it is easy to test.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

REASON_MANUAL = "manual"
#: Last-octet distance at which two MACs may belong to one device.
NEAR_MAC_DISTANCE = 3

_MAC_RE = re.compile(r"^[0-9a-f]{2}([:\-]?[0-9a-f]{2}){5}$")
_UUID_RE = re.compile(
    r"^(uuid:)?([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})"
)
_JUNK_SERIALS = {"unknown", "none", "null", "n/a", "na", "default", "serial"}
_MIN_ID_LENGTH = 10  # shorter identifier values are too generic to trust
_MIN_SERIAL_LENGTH = 6
_MIN_HOST_MODEL_LENGTH = 6  # "nestaudio"; shorter models are common words
#: An id shared by more devices than this is a hub's, not a device's.
_MAX_SHARED_ID = 6
_PREFIX_RE = re.compile(r"^[a-z][a-z0-9]*[_:\-](.+)$")
_EUI64_RE = re.compile(r"(?:^|[^0-9a-f]|0x)([0-9a-f]{16})$")


@dataclass(slots=True)
class Fragment:
    """What one source record knows about a device, for matching."""

    ci_id: str  # the record id (stable)
    name: str
    domains: list[str] = field(default_factory=list)
    manufacturer: str | None = None
    connections: set[tuple[str, str]] = field(default_factory=set)
    identifiers: set[tuple[str, str]] = field(default_factory=set)
    serial_number: str | None = None
    model: str | None = None
    # Service devices, Supervisor apps etc. never merge automatically.
    auto: bool = True
    # A network-only record (seen by the router, not in HA).
    network_only: bool = False


@dataclass(slots=True)
class Reconciliation:
    """Outcome: groups of record ids, why they matched, and suggestions."""

    groups: list[list[str]]
    reasons: dict[str, set[str]]  # record id -> reasons it joined its group
    suggestions: list[tuple[str, str, str]]  # (record a, record b, reason)


def pair(a: str, b: str) -> tuple[str, str]:
    """Order-independent key for two record ids."""
    return (a, b) if a <= b else (b, a)


def _norm_mac(value: str) -> str | None:
    value = value.strip().lower()
    if not _MAC_RE.match(value):
        return None
    digits = re.sub(r"[^0-9a-f]", "", value)
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def _norm_uuid(value: str) -> str | None:
    match = _UUID_RE.match(value.strip().lower())
    return match.group(2).replace("-", "") if match else None


def _valid_serial(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().lower()
    if len(value) < _MIN_SERIAL_LENGTH or value in _JUNK_SERIALS:
        return None
    if len(set(value)) == 1 or value in "1234567890":
        return None
    return value


def strong_keys(frag: Fragment) -> dict[str, str]:
    """Strong identity keys of a fragment, mapped to the reason name."""
    keys: dict[str, str] = {}
    for kind, value in frag.connections:
        if kind == "mac" and (mac := _norm_mac(value)):
            keys[f"mac:{mac}"] = "mac"
        elif kind == "upnp":
            uuid = _norm_uuid(value)
            keys[f"uuid:{uuid}" if uuid else f"upnp:{value.lower()}"] = "upnp"
        elif kind == "bluetooth" and (mac := _norm_mac(value)):
            keys[f"bt:{mac}"] = "bluetooth"
        elif kind == "zigbee":
            keys[f"zigbee:{value.lower()}"] = "zigbee"
    for _domain, value in frag.identifiers:
        if not isinstance(value, str):
            continue
        if mac := _norm_mac(value):
            keys.setdefault(f"mac:{mac}", "mac")
        elif uuid := _norm_uuid(value):
            keys.setdefault(f"uuid:{uuid}", "identifier")
        elif len(value) >= _MIN_ID_LENGTH:
            # The same vendor id under two integrations (tuya + xtend_tuya).
            keys.setdefault(f"id:{value.lower()}", "identifier")
    if serial := _valid_serial(frag.serial_number):
        keys[f"serial:{serial}"] = "serial_number"
    return keys


def _id_key(value: str) -> str | None:
    """The strong key an identifier value would get."""
    if mac := _norm_mac(value):
        return f"mac:{mac}"
    if uuid := _norm_uuid(value):
        return f"uuid:{uuid}"
    return f"id:{value}" if len(value) >= _MIN_ID_LENGTH else None


def prefixed_keys(frag: Fragment) -> set[str]:
    """Keys of the vendor ids behind a prefix ("local_<id>" -> "<id>")."""
    keys: set[str] = set()
    for _domain, value, *_rest in frag.identifiers:
        if not isinstance(value, str) or _norm_mac(value) or _norm_uuid(value):
            continue
        match = _PREFIX_RE.match(value.lower())
        if match is None or not any(c.isdigit() for c in match.group(1)):
            continue
        if key := _id_key(match.group(1)):
            keys.add(key)
    return keys


def macs_in_zigbee(frag: Fragment) -> set[str]:
    """MACs a Zigbee address was made from.

    Chips with wifi and Zigbee put ff:fe in the middle of their MAC to get
    the 8-byte Zigbee address (EUI-64), some also flip the "local" bit.
    """
    values = [v for kind, v in frag.connections if kind == "zigbee"]
    values += [i[1] for i in frag.identifiers if isinstance(i[1], str)]
    macs: set[str] = set()
    for value in values:
        value = value.lower()
        if re.fullmatch(r"([0-9a-f]{2}:){7}[0-9a-f]{2}", value):
            value = value.replace(":", "")
        match = _EUI64_RE.search(value)
        if match is None or match.group(1)[6:10] != "fffe":
            continue
        digits = match.group(1)[:6] + match.group(1)[10:]
        for first in (int(digits[:2], 16), int(digits[:2], 16) ^ 0x02):
            if mac := _norm_mac(f"{first:02x}{digits[2:]}"):
                macs.add(mac)
    return macs


def norm_name(name: str | None) -> str:
    """Lower-case alphanumerics only, without a leading "[TV]"-style tag."""
    name = re.sub(r"^\s*\[[^\]]*\]\s*", "", (name or "").lower())
    return re.sub(r"[^0-9a-z]", "", name)


def _norm_maker(maker: str | None) -> str:
    words = re.findall(r"[0-9a-z]+", (maker or "").lower())
    return words[0] if words else ""


def weak_reason(a: Fragment, b: Fragment) -> str | None:
    """Why two fragments might be the same device, or None."""
    if set(a.domains) & set(b.domains):
        return None  # one integration never reports a device twice
    if a.network_only and b.network_only:
        return None
    na, nb = norm_name(a.name), norm_name(b.name)
    if len(na) < 4 or len(nb) < 4:
        return None
    if na == nb:
        return "same_name"
    ma, mb = _norm_maker(a.manufacturer), _norm_maker(b.manufacturer)
    short, long_ = sorted((na, nb), key=len)
    if ma and ma == mb and len(short) >= 6 and short in long_:
        return "similar_name"
    return None


class _Groups:
    """Union-find that refuses to join groups containing a split pair."""

    def __init__(self, ids: Iterable[str], splits: set[tuple[str, str]]) -> None:
        self.parent = {i: i for i in ids}
        self.members = {i: {i} for i in self.parent}
        self.splits = splits

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: str, b: str) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if any(
            pair(x, y) in self.splits
            for x in self.members[ra]
            for y in self.members[rb]
        ):
            return False
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra] |= self.members.pop(rb)
        return True


def _model_pairs(
    candidates: list[Fragment], groups: _Groups
) -> list[tuple[Fragment, Fragment, str]]:
    """Devices that only their model ties together, when that is unambiguous.

    Two devices of one maker and model from different integrations, or one
    device and one network client named after its model ("nest-audio"). With
    a third candidate it is a guess, so nothing is suggested.
    """
    by_id = {f.ci_id: f for f in candidates}
    in_ha: set[str] = set()
    addressed: set[str] = set()  # groups with a hardware address
    domains: dict[str, set[str]] = defaultdict(set)
    for frag in candidates:
        gid = groups.find(frag.ci_id)
        domains[gid] |= set(frag.domains)
        if not frag.network_only:
            in_ha.add(gid)
        if any(k in ("mac", "zigbee", "bluetooth") for k, _ in frag.connections):
            addressed.add(gid)
    by_model: dict[str, set[str]] = defaultdict(set)
    by_maker_model: dict[tuple[str, str], set[str]] = defaultdict(set)
    hosts: dict[str, set[str]] = defaultdict(set)
    for frag in candidates:
        gid = groups.find(frag.ci_id)
        if frag.network_only:
            if gid not in in_ha:
                hosts[re.sub(r"\d+$", "", norm_name(frag.name))].add(frag.ci_id)
            continue
        model = norm_name(frag.model)
        if len(model) >= _MIN_HOST_MODEL_LENGTH:
            by_model[model].add(gid)
        if (
            (maker := _norm_maker(frag.manufacturer))
            and len(model) >= 4
            and any(c.isdigit() for c in model)
            and any(c.isalpha() for c in model)
        ):
            by_maker_model[maker, model].add(gid)

    def member(gid: str) -> Fragment:
        # Any Home Assistant member stands for its group.
        return by_id[min(m for m in groups.members[gid] if m in by_id)]

    found: list[tuple[Fragment, Fragment, str]] = []
    for gids in by_maker_model.values():
        if len(gids) != 2 or gids <= addressed:
            continue
        a, b = sorted(gids)
        if not domains[a] & domains[b]:
            found.append((member(a), member(b), "same_model"))
    for model, gids in by_model.items():
        # "nest-audio" and "nest-audio-2" are two devices: not clear which.
        clients = hosts.get(re.sub(r"\d+$", "", model), set())
        if len(gids) != 1 or len(clients) != 1 or gids <= addressed:
            continue
        client = by_id[next(iter(clients))]
        if norm_name(client.name) == model:
            found.append((member(next(iter(gids))), client, "host_model"))
    return found


def reconcile(
    fragments: list[Fragment],
    links: set[tuple[str, str]],
    splits: set[tuple[str, str]],
) -> Reconciliation:
    """Group fragments that describe the same device."""
    by_id = {f.ci_id: f for f in fragments}
    groups = _Groups(by_id, splits)
    reasons: dict[str, set[str]] = defaultdict(set)

    def join(a: str, b: str, reason: str) -> None:
        if groups.union(a, b):
            reasons[a].add(reason)
            reasons[b].add(reason)

    # 1. Manual links always win (unless the user split the pair later).
    for a, b in sorted(links):
        if a in by_id and b in by_id:
            join(a, b, REASON_MANUAL)

    # 2. Strong identifiers.
    owners: dict[str, list[str]] = defaultdict(list)
    key_reason: dict[str, str] = {}
    for frag in fragments:
        if not frag.auto or frag.network_only:
            continue
        for key, reason in strong_keys(frag).items():
            owners[key].append(frag.ci_id)
            key_reason[key] = reason
    for key, ids in sorted(owners.items()):
        for other in ids[1:]:
            join(ids[0], other, key_reason[key])

    # 3. Weak signals become suggestions between different groups. Comparing
    # every pair is O(n^2) and took over a second per rebuild on a Raspberry
    # Pi, so only pairs that share a normalised name or a manufacturer are
    # looked at; the outcome is the same as checking every pair.
    candidates = [f for f in fragments if f.auto]
    names = [norm_name(f.name) for f in candidates]
    by_name: dict[str, list[int]] = defaultdict(list)
    by_maker: dict[str, list[int]] = defaultdict(list)
    for i, frag in enumerate(candidates):
        if len(names[i]) < 4:
            continue
        by_name[names[i]].append(i)
        if len(names[i]) >= 6 and (maker := _norm_maker(frag.manufacturer)):
            by_maker[maker].append(i)
    pairs: set[tuple[int, int]] = set()
    for bucket in by_name.values():
        pairs.update((a, b) for n, a in enumerate(bucket) for b in bucket[n + 1 :])
    for bucket in by_maker.values():
        for n, a in enumerate(bucket):
            for b in bucket[n + 1 :]:
                short, long_ = sorted((names[a], names[b]), key=len)
                if short in long_:
                    pairs.add((a, b))

    # Nearly the same MAC (one network card of a device next to another, e.g.
    # wired and wifi): only a suggestion, because devices bought together can
    # have consecutive MACs too. Both may not be network-only (a merge needs a
    # Home Assistant device).
    by_prefix: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for i, frag in enumerate(candidates):
        for kind, value in frag.connections:
            if kind == "mac" and (mac := _norm_mac(value)):
                by_prefix[mac[:-3]].append((int(mac[-2:], 16), i))
    near_pairs: set[tuple[int, int]] = set()
    for bucket in by_prefix.values():
        for n, (last_a, a) in enumerate(bucket):
            for last_b, b in bucket[n + 1 :]:
                if a != b and 0 < abs(last_a - last_b) <= NEAR_MAC_DISTANCE:
                    near_pairs.add((min(a, b), max(a, b)))

    suggestions: dict[tuple[str, str], tuple[str, str, str]] = {}

    def suggest(a: Fragment, b: Fragment, reason: str) -> None:
        if a.network_only and b.network_only:
            return  # a merge needs a Home Assistant device
        if set(a.domains) & set(b.domains) or pair(a.ci_id, b.ci_id) in splits:
            return
        ga, gb = groups.find(a.ci_id), groups.find(b.ci_id)
        if ga != gb and pair(ga, gb) not in suggestions:
            suggestions[pair(ga, gb)] = (a.ci_id, b.ci_id, reason)

    # Ids that say the same thing in another form.
    known: dict[str, list[Fragment]] = defaultdict(list)
    prefixed: dict[str, list[Fragment]] = defaultdict(list)
    for frag in candidates:
        for key in strong_keys(frag):
            known[key].append(frag)
        for key in prefixed_keys(frag):
            prefixed[key].append(frag)
    for frag in candidates:
        for mac in sorted(macs_in_zigbee(frag)):
            for other in known.get(f"mac:{mac}", ()):
                suggest(frag, other, "zigbee_mac")
    for key, frags in prefixed.items():
        same = [*frags, *known.get(key, ())]
        if len(same) > _MAX_SHARED_ID:
            continue
        for n, a in enumerate(frags):
            for b in same[n + 1 :]:
                suggest(a, b, "vendor_id")

    for i, j in sorted(near_pairs):
        a, b = candidates[i], candidates[j]
        if pair(a.ci_id, b.ci_id) in splits or (a.network_only and b.network_only):
            continue
        ga, gb = groups.find(a.ci_id), groups.find(b.ci_id)
        if ga != gb and pair(ga, gb) not in suggestions:
            suggestions[pair(ga, gb)] = (a.ci_id, b.ci_id, "near_mac")
    weak: dict[tuple[str, str], tuple[str, str, str]] = {}
    for i, j in sorted(pairs):
        a, b = candidates[i], candidates[j]
        if pair(a.ci_id, b.ci_id) in splits:
            continue
        ga, gb = groups.find(a.ci_id), groups.find(b.ci_id)
        if ga == gb or pair(ga, gb) in suggestions or pair(ga, gb) in weak:
            continue
        if reason := weak_reason(a, b):
            weak[pair(ga, gb)] = (a.ci_id, b.ci_id, reason)
    # A name that fits several devices proves nothing: "Raspberry Pi" next
    # to three Raspberry Pis is one chance in three. A group whose name
    # matches two or more other groups that do not carry exactly the same
    # name as each other (one device seen by several integrations) gets no
    # suggestion.
    partners: dict[str, set[str]] = defaultdict(set)
    for ga, gb in weak:
        partners[ga].add(gb)
        partners[gb].add(ga)
    ambiguous = {
        g
        for g, others in partners.items()
        if len(others) > 1
        and any(
            weak.get(pair(x, y), ("", "", ""))[2] != "same_name"
            for x in others
            for y in others
            if x < y
        )
    }
    for key, value in weak.items():
        if not ambiguous & set(key):
            suggestions[key] = value

    for a, b, reason in _model_pairs(candidates, groups):
        suggest(a, b, reason)

    result = [sorted(m) for m in groups.members.values()]
    result.sort()
    return Reconciliation(result, dict(reasons), list(suggestions.values()))
