"""Tests for the Zigbee mesh (neighbour tables -> uplinks on the map)."""

from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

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

    def device(ieee: str, name: str, via=None):
        return reg.async_get_or_create(
            config_entry_id=src.entry_id,
            identifiers={("zha", ieee)},
            connections={(dr.CONNECTION_ZIGBEE, ieee)},
            name=name,
            via_device=via,
        )

    device(C, "Coordinator")
    for ieee, name in ((R1, "Plug 1"), (R2, "Plug 2"), (E, "Sensor")):
        device(ieee, name, via=("zha", C))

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
