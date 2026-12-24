"""Tests for the Zigbee mesh (neighbour tables -> uplinks on the map)."""

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.mesh import (
    CHILD,
    COORDINATOR,
    END_DEVICE,
    PARENT,
    ROUTER,
    SIBLING,
    NeighborEntry,
    build_tree,
    normalize_ieee,
    parse_z2m_networkmap,
)

C = "00:00:00:00:00:00:00:01"
R1 = "00:00:00:00:00:00:00:02"
R2 = "00:00:00:00:00:00:00:03"
E = "00:00:00:00:00:00:00:04"


def _entries() -> list[NeighborEntry]:
    return [
        # Coordinator sees router 1 (depth 1).
        NeighborEntry(C, R1, SIBLING, 200, 1, ROUTER),
        NeighborEntry(R1, C, SIBLING, 190, 0, COORDINATOR),
        # Router 2 only hears router 1 well; it is one hop further.
        NeighborEntry(R1, R2, SIBLING, 120, 2, ROUTER),
        NeighborEntry(R2, R1, SIBLING, 110, 1, ROUTER),
        NeighborEntry(R2, C, SIBLING, 30, 0, COORDINATOR),
        # End device is a child of router 2.
        NeighborEntry(R2, E, CHILD, 90, 3, END_DEVICE),
    ]


def test_build_tree() -> None:
    """End devices hang under their parent, routers under the best closer router."""
    tree = build_tree(_entries())
    assert tree[C].parent is None
    assert tree[R1].parent == C
    assert tree[R2].parent == R1  # lower depth wins
    assert tree[E].parent == R2 and tree[E].lqi == 90
    assert tree[E].neighbors[R2] == (PARENT, 90)


def test_loops_are_broken() -> None:
    """Contradicting snapshots never make a loop."""
    tree = build_tree(
        [NeighborEntry(R1, R2, PARENT, 50), NeighborEntry(R2, R1, PARENT, 60)]
    )
    assert tree[R1].parent is None or tree[R2].parent is None


def test_parse_z2m() -> None:
    """Zigbee2MQTT raw maps: target reported source."""
    payload = {
        "data": {
            "type": "raw",
            "value": {
                "nodes": [
                    {"ieeeAddr": "0x0000000000000001", "type": "Coordinator"},
                    {"ieeeAddr": "0x0000000000000004", "type": "EndDevice"},
                ],
                "links": [
                    {
                        "source": {"ieeeAddr": "0x0000000000000001"},
                        "target": {"ieeeAddr": "0x0000000000000004"},
                        "relationship": 0,
                        "lqi": 77,
                        "depth": 0,
                    }
                ],
            },
        },
        "status": "ok",
    }
    entries = parse_z2m_networkmap(payload)
    assert entries == [NeighborEntry(E, C, PARENT, 77, 0, COORDINATOR)]
    assert build_tree(entries)[E].parent == C
    assert normalize_ieee("0x00158D0001A2B3C4") == "00:15:8d:00:01:a2:b3:c4"


async def test_mesh_on_inventory(hass: HomeAssistant) -> None:
    """ZHA devices are linked to the router they talk through."""
    src = MockConfigEntry(domain="zha")
    src.add_to_hass(hass)
    reg = dr.async_get(hass)

    def device(ieee: str, name: str, via: str | None = None):
        return reg.async_get_or_create(
            config_entry_id=src.entry_id,
            identifiers={("zha", ieee)},
            connections={(dr.CONNECTION_ZIGBEE, ieee)},
            name=name,
            via_device_id=via,
        )

    coordinator = device(C, "Coordinator")
    for ieee, name in ((R1, "Plug 1"), (R2, "Plug 2"), (E, "Sensor")):
        device(ieee, name, via=coordinator.id)

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.homecmdb.inventory.read_zha", return_value=_entries()
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        manager = entry.runtime_data
        manager.async_rebuild()
    by_name = {ci.name: ci for ci in manager.cis.values()}
    sensor, plug2 = by_name["Sensor"], by_name["Plug 2"]
    assert sensor.mesh_parent == plug2.ci_id and sensor.mesh_lqi == 90
    assert sensor.mesh_role == END_DEVICE
    uplinks = {
        (r.from_ci, r.to_ci)
        for r in manager.relationships
        if r.type == "connected_to" and r.source == "zigbee_mesh"
    }
    assert (sensor.ci_id, plug2.ci_id) in uplinks
    assert (plug2.ci_id, by_name["Plug 1"].ci_id) in uplinks
    # The static via_device link to the coordinator is replaced.
    assert not any(
        r.from_ci == sensor.ci_id and r.to_ci == by_name["Coordinator"].ci_id
        for r in manager.relationships
    )


def _zwave_node(node_id, repeaters=None, controller=False, routing=True):
    from types import SimpleNamespace

    lwr = None if repeaters is None else SimpleNamespace(data={"repeaters": repeaters})
    return SimpleNamespace(
        node_id=node_id,
        is_controller_node=controller,
        is_routing=routing,
        is_listening=routing,
        statistics=SimpleNamespace(lwr=lwr),
    )


async def test_zwave_mesh(hass: HomeAssistant) -> None:
    """Z-Wave nodes hang off the last repeater of their last working route."""
    from types import SimpleNamespace

    from homeassistant.config_entries import ConfigEntryState

    zw = MockConfigEntry(domain="zwave_js")
    zw.add_to_hass(hass)
    nodes = {
        1: _zwave_node(1, controller=True),
        2: _zwave_node(2, []),  # direct to the controller
        3: _zwave_node(3, [2]),  # through node 2
        4: _zwave_node(4, None, routing=False),  # no route known yet
    }
    zw.runtime_data = SimpleNamespace(
        client=SimpleNamespace(
            driver=SimpleNamespace(
                controller=SimpleNamespace(home_id=3842, nodes=nodes)
            )
        )
    )
    zw.mock_state(hass, ConfigEntryState.LOADED)
    hass.config.components.add("zwave_js")
    dev_reg = dr.async_get(hass)
    devices = {
        n: dev_reg.async_get_or_create(
            config_entry_id=zw.entry_id,
            identifiers={("zwave_js", f"3842-{n}")},
            name=f"Z-Wave {n}",
        )
        for n in nodes
    }

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    by_device = {c.ha_device_id: c for c in manager.cis.values() if c.ha_device_id}
    ci = {n: by_device[devices[n].id] for n in nodes}
    assert ci[2].mesh_parent == ci[1].ci_id
    assert ci[3].mesh_parent == ci[2].ci_id
    assert ci[3].transport == "zwave" and ci[2].mesh_role == ROUTER
    assert ci[1].mesh_role == COORDINATOR
    assert ci[4].mesh_parent is None
    rels = {(r.from_ci, r.to_ci, r.source) for r in manager.relationships}
    assert (ci[3].ci_id, ci[2].ci_id, "zigbee_mesh") in rels
    # Not really loaded: keep HA from unloading Z-Wave JS at teardown.
    zw.mock_state(hass, ConfigEntryState.NOT_LOADED)
