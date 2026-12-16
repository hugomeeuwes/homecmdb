"""Zigbee and Z-Wave mesh: through which router or coordinator each device talks.

Zigbee devices keep a neighbour table: for each neighbour the relationship
(parent, child, sibling), the link quality (LQI) and the neighbour's depth in
the network. A mesh source reads those tables from an integration that
already has them and returns them in a vendor-neutral shape; ``build_tree``
turns them into one uplink per device for the map.

Sources:

* ZHA: reads the topology ZHA itself scans (every few hours); no extra radio
  traffic and nothing to set up.
* Zigbee2MQTT: listens for the network map Zigbee2MQTT publishes over MQTT
  and asks for one now and then (``Z2M_INTERVAL``), because Zigbee2MQTT does
  not scan by itself. A map someone opens in the Zigbee2MQTT frontend is
  picked up too.

* Z-Wave JS: the last working route of each node (see ``read_zwave``).

Philips Hue and other bridges do not share their mesh; their devices stay
linked to the bridge.
"""

from __future__ import annotations

import importlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval

_LOGGER = logging.getLogger(__name__)

PARENT = "parent"
CHILD = "child"
SIBLING = "sibling"
OTHER = "other"

COORDINATOR = "coordinator"
ROUTER = "router"
END_DEVICE = "end_device"

#: How often Zigbee2MQTT is asked for a network map (it queries every
#: router, so not too often).
Z2M_INTERVAL = timedelta(hours=6)
Z2M_FIRST_REQUEST = 120  # seconds after start

_Z2M_ID = re.compile(r"^zigbee2mqtt_(?:bridge_)?(0x[0-9a-fA-F]{16})$")
_ZWAVE_ID = re.compile(r"^(\d+)-(\d+)$")


@dataclass(slots=True, frozen=True)
class NeighborEntry:
    """One line of a device's neighbour table."""

    reporter: str  # IEEE of the device whose table this is
    neighbor: str  # IEEE of the neighbour
    relationship: str  # the neighbour is the reporter's parent / child / sibling
    lqi: int | None = None
    depth: int | None = None  # depth of the neighbour
    neighbor_type: str | None = None  # coordinator / router / end_device


def normalize_ieee(value: Any) -> str | None:
    """IEEE address as 16 lower-case hex digits with colons, or None."""
    text = re.sub(r"[^0-9a-f]", "", str(value or "").lower().removeprefix("0x"))
    if len(text) != 16:
        return None
    return ":".join(text[i : i + 2] for i in range(0, 16, 2))


def z2m_ieee(identifier: tuple[str, str]) -> str | None:
    """IEEE address in a Zigbee2MQTT device identifier, if it is one."""
    domain, value = identifier
    if domain != "mqtt" or not (match := _Z2M_ID.match(str(value))):
        return None
    return normalize_ieee(match.group(1))


def _relationship(value: Any) -> str:
    """Map relationship names (ZHA) and numbers (Zigbee spec, Z2M)."""
    text = str(getattr(value, "name", value)).lower()
    return {
        "parent": PARENT,
        "0": PARENT,
        "child": CHILD,
        "1": CHILD,
        "sibling": SIBLING,
        "2": SIBLING,
    }.get(text, OTHER)


def _device_type(value: Any) -> str | None:
    text = str(getattr(value, "name", value)).lower().replace(" ", "")
    if text in ("coordinator", "0"):
        return COORDINATOR
    if text in ("router", "1"):
        return ROUTER
    if text in ("enddevice", "end_device", "2"):
        return END_DEVICE
    return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional(module: str) -> Any:
    """Import an integration HomeCMDB only uses when it is already set up.

    Not a manifest (after_)dependency on purpose: that would make Home
    Assistant install ZHA's and MQTT's libraries for every user.
    """
    return importlib.import_module(f"homeassistant.components.{module}")


def read_zha(hass: HomeAssistant) -> list[NeighborEntry]:
    """Neighbour tables ZHA has scanned (empty when ZHA is not running)."""
    if "zha" not in hass.config.components:
        return []
    try:
        helpers = _optional("zha.helpers")
        topology = helpers.get_zha_gateway(hass).application_controller.topology
        tables = dict(topology.neighbors)
    except Exception:
        _LOGGER.debug("ZHA topology not available", exc_info=True)
        return []
    entries: list[NeighborEntry] = []
    for reporter, neighbors in tables.items():
        rep = normalize_ieee(reporter)
        for item in neighbors or ():
            ieee = normalize_ieee(getattr(item, "ieee", None))
            if rep is None or ieee is None or ieee == rep:
                continue
            entries.append(
                NeighborEntry(
                    reporter=rep,
                    neighbor=ieee,
                    relationship=_relationship(getattr(item, "relationship", None)),
                    lqi=_int(getattr(item, "lqi", None)),
                    depth=_int(getattr(item, "depth", None)),
                    neighbor_type=_device_type(getattr(item, "device_type", None)),
                )
            )
    return entries


def zwave_key(identifier: tuple[str, str]) -> str | None:
    """Mesh key of a Z-Wave JS device identifier ("<home id>-<node id>")."""
    domain, value = identifier
    if domain != "zwave_js" or not (match := _ZWAVE_ID.match(str(value))):
        return None
    return f"zwave:{match.group(1)}-{match.group(2)}"


def read_zwave(hass: HomeAssistant) -> list[NeighborEntry]:
    """Uplinks of Z-Wave devices from Z-Wave JS's last working routes.

    Z-Wave JS keeps per node the route of the last successful message
    (``statistics.lwr``): the repeaters between the controller and the node.
    The node's uplink is the last repeater, or the controller when the route
    is direct. A node that never talked since Z-Wave JS started has no
    route yet and keeps HA's link to the controller.
    """
    if "zwave_js" not in hass.config.components:
        return []
    entries: list[NeighborEntry] = []
    for entry in hass.config_entries.async_loaded_entries("zwave_js"):
        try:
            driver = entry.runtime_data.client.driver
            home_id = driver.controller.home_id
            nodes = dict(driver.controller.nodes)
        except Exception:
            _LOGGER.debug("Z-Wave JS not available", exc_info=True)
            continue
        if not home_id:
            continue

        def key(node_id: Any, home_id: Any = home_id) -> str:
            return f"zwave:{home_id}-{node_id}"

        def role(node: Any) -> str:
            if getattr(node, "is_controller_node", False):
                return COORDINATOR
            if getattr(node, "is_routing", False) and getattr(
                node, "is_listening", False
            ):
                return ROUTER
            return END_DEVICE

        controller = next(
            (n for n in nodes.values() if getattr(n, "is_controller_node", False)),
            None,
        )
        if controller is None:
            continue
        for node_id, node in nodes.items():
            if node is controller:
                continue
            # No statistics yet (node silent since start) or an older library.
            lwr = getattr(getattr(node, "statistics", None), "lwr", None)
            data = getattr(lwr, "data", None)
            if not isinstance(data, dict):
                continue
            try:
                repeaters = [int(r) for r in data.get("repeaters") or []]
            except (TypeError, ValueError):
                continue
            up = repeaters[-1] if repeaters else controller.node_id
            if up not in nodes or up == node_id:
                continue
            entries.append(
                NeighborEntry(
                    reporter=key(node_id),
                    neighbor=key(up),
                    relationship=PARENT,
                    neighbor_type=role(nodes[up]),
                )
            )
            entries.append(
                NeighborEntry(
                    reporter=key(up),
                    neighbor=key(node_id),
                    relationship=CHILD,
                    neighbor_type=role(node),
                )
            )
    return entries


def parse_z2m_networkmap(payload: Any) -> list[NeighborEntry] | None:
    """Neighbour entries from a Zigbee2MQTT raw network map response."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or data.get("type") != "raw":
        return None
    value = data.get("value") or {}
    types = {
        normalize_ieee(node.get("ieeeAddr")): _device_type(node.get("type"))
        for node in value.get("nodes") or []
        if isinstance(node, dict)
    }
    entries: list[NeighborEntry] = []
    for link in value.get("links") or []:
        if not isinstance(link, dict):
            continue
        # Zigbee2MQTT: "target" reported "source" in its neighbour table.
        neighbor = normalize_ieee((link.get("source") or {}).get("ieeeAddr"))
        reporter = normalize_ieee((link.get("target") or {}).get("ieeeAddr"))
        if neighbor is None or reporter is None or neighbor == reporter:
            continue
        entries.append(
            NeighborEntry(
                reporter=reporter,
                neighbor=neighbor,
                relationship=_relationship(link.get("relationship")),
                lqi=_int(link.get("lqi", link.get("linkquality"))),
                depth=_int(link.get("depth")),
                neighbor_type=types.get(neighbor),
            )
        )
    return entries


class Zigbee2MqttMesh:
    """Keeps the latest network map of each Zigbee2MQTT instance."""

    def __init__(self, hass: HomeAssistant, on_update: Callable[[], None]) -> None:
        """Initialise; nothing happens until ``async_setup``."""
        self.hass = hass
        self._on_update = on_update
        self.entries: dict[str, list[NeighborEntry]] = {}  # base topic -> map
        self._bases: set[str] = set()
        self._unsubs: list[Callable[[], None]] = []

    async def async_setup(self) -> None:
        """Listen on MQTT when it is set up; ask for a map now and then."""
        if "mqtt" not in self.hass.config.components:
            return
        try:
            mqtt = _optional("mqtt")
            self._unsubs.append(
                await mqtt.async_subscribe(
                    self.hass, "+/bridge/state", self._on_state, qos=0, encoding=None
                )
            )
            self._unsubs.append(
                await mqtt.async_subscribe(
                    self.hass,
                    "+/bridge/response/networkmap",
                    self._on_map,
                    qos=0,
                    encoding=None,
                )
            )
        except Exception:
            _LOGGER.debug("Cannot listen to Zigbee2MQTT", exc_info=True)
            return
        self._unsubs.append(
            async_call_later(self.hass, Z2M_FIRST_REQUEST, self._request)
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._request, Z2M_INTERVAL)
        )

    @callback
    def async_shutdown(self) -> None:
        """Stop listening."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    @callback
    def _on_state(self, msg: Any) -> None:
        self._bases.add(msg.topic.split("/", 1)[0])

    @callback
    def _on_map(self, msg: Any) -> None:
        try:
            payload = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        entries = parse_z2m_networkmap(payload)
        if entries is None:
            return
        self.entries[msg.topic.split("/", 1)[0]] = entries
        self._on_update()

    @callback
    def _request(self, _now: Any = None) -> None:
        mqtt = _optional("mqtt")
        for base in self._bases:
            self.hass.async_create_task(
                mqtt.async_publish(
                    self.hass,
                    f"{base}/bridge/request/networkmap",
                    json.dumps({"type": "raw", "routes": False}),
                )
            )

    def all_entries(self) -> list[NeighborEntry]:
        """Entries of every Zigbee2MQTT instance."""
        return [e for entries in self.entries.values() for e in entries]


@dataclass(slots=True)
class MeshNode:
    """Mesh data of one device."""

    parent: str | None = None  # IEEE of the uplink
    lqi: int | None = None  # link quality to the uplink
    device_type: str | None = None
    # IEEE -> (relationship from this device's view, LQI)
    neighbors: dict[str, tuple[str, int | None]] | None = None


def build_tree(entries: list[NeighborEntry]) -> dict[str, MeshNode]:
    """One uplink per device from neighbour tables.

    End devices: their parent (from their own table or a router's child
    entry). Routers have no parent in Zigbee; their uplink is the best
    neighbour closer to the coordinator (lower depth) with the best LQI.
    """
    nodes: dict[str, MeshNode] = {}
    depth: dict[str, int] = {}

    def node(ieee: str) -> MeshNode:
        return nodes.setdefault(ieee, MeshNode(neighbors={}))

    candidates: dict[str, list[tuple[int, str]]] = {}
    for e in entries:
        rep, nb = node(e.reporter), node(e.neighbor)
        if e.neighbor_type:
            nb.device_type = e.neighbor_type
        if e.depth is not None:
            depth[e.neighbor] = e.depth
        lqi = e.lqi
        rep.neighbors[e.neighbor] = (e.relationship, lqi)
        back = {PARENT: CHILD, CHILD: PARENT}.get(e.relationship, e.relationship)
        nb.neighbors.setdefault(e.reporter, (back, lqi))
        if e.relationship == PARENT:
            candidates.setdefault(e.reporter, []).append((lqi or 0, e.neighbor))
        elif e.relationship == CHILD:
            candidates.setdefault(e.neighbor, []).append((lqi or 0, e.reporter))
    for ieee, found in candidates.items():
        lqi, parent = max(found)
        nodes[ieee].parent, nodes[ieee].lqi = parent, lqi or None
    for ieee, n in nodes.items():
        if n.device_type == COORDINATOR:
            depth[ieee] = 0
    for ieee, n in nodes.items():
        if n.parent or n.device_type in (COORDINATOR, END_DEVICE):
            continue
        own = depth.get(ieee)
        options = [
            (lqi or 0, -depth[other], other)
            for other, (rel, lqi) in n.neighbors.items()
            if rel != CHILD
            and other in depth
            and nodes[other].device_type in (COORDINATOR, ROUTER)
            and (depth[other] < own if own is not None else depth[other] == 0)
        ]
        if options:
            lqi, _, parent = max(options)
            n.parent, n.lqi = parent, lqi or None
    # Break loops (neighbour tables are snapshots taken at different times):
    # cut the link that closes the loop.
    for start in list(nodes):
        seen = {start}
        prev, cur = start, nodes[start].parent
        while cur is not None and cur in nodes:
            if cur in seen:
                nodes[prev].parent = nodes[prev].lqi = None
                break
            seen.add(cur)
            prev, cur = cur, nodes[cur].parent
    return nodes
