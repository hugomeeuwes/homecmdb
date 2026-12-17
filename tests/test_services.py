"""Tests for service mapping (business services and what they need)."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.models import ConfigurationItem, Relationship
from custom_components.homecmdb.problems import Problem, count_dependents, prioritise
from custom_components.homecmdb.services import map_services, service_closure


def _ci(ci_id: str, cls: str = "hardware") -> ConfigurationItem:
    return ConfigurationItem(ci_id=ci_id, name=ci_id, ci_class=cls, first_seen="x")


def _rel(a: str, kind: str, b: str) -> Relationship:
    return Relationship(a, b, kind, "test")


def test_closure_follows_the_stack() -> None:
    """Service -> app -> container -> VM -> node -> host, its disk and NIC."""
    rels = [
        _rel("photos", "depends_on", "app"),
        _rel("app", "runs_on", "container"),
        _rel("container", "runs_on", "vm"),
        _rel("vm", "runs_on", "node"),
        _rel("node", "runs_on", "host"),
        _rel("disk", "part_of", "host"),
        _rel("nic", "passthrough_to", "vm"),
        _rel("host", "connected_to", "switch"),
        _rel("switch", "connected_to", "router"),
        _rel("other", "runs_on", "vm"),  # a neighbour, not needed
        _rel("container", "part_of", "stack"),  # not followed upwards
        _rel("router", "connected_to", "switch"),  # a loop ends
    ]
    order = service_closure("photos", rels)
    assert order[0] == "app"
    assert set(order) == {
        "app",
        "container",
        "vm",
        "node",
        "host",
        "disk",
        "nic",
        "switch",
        "router",
    }


def test_map_and_priority() -> None:
    """Members know their services; problems on them weigh more."""
    cis = {
        c.ci_id: c for c in (_ci("photos", "business_service"), _ci("nas"), _ci("tv"))
    }
    rels = [_rel("photos", "depends_on", "nas")]
    assert map_services(cis, rels) == {"photos": ["nas"]}
    assert cis["nas"].used_by_services == ["photos"]
    assert cis["tv"].used_by_services == []
    deps = count_dependents([])
    on_nas = Problem("a", "offline", "warning", ["nas"], "x")
    on_tv = Problem("b", "offline", "warning", ["tv"], "x")
    assert prioritise(on_nas, cis, deps) == prioritise(on_tv, cis, deps) + 5


async def test_service_in_inventory(hass: HomeAssistant) -> None:
    """A service added by hand gets its members on every rebuild."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    nas = manager.async_add_manual("NAS", "hardware", ip="192.168.1.9")
    disk = manager.async_add_manual("Disk", "hardware")
    manager.async_add_relation(disk, "part_of", nas)
    photos = manager.async_add_manual("Photos", "business_service")
    manager.async_add_relation(photos, "depends_on", nas)
    assert set(manager.cis[photos].service_members) == {nas, disk}
    assert manager.cis[disk].used_by_services == [photos]
    assert manager.services == {photos: manager.cis[photos].service_members}
    assert manager.cis[photos].as_dict()["service_members"]


def test_plain_service_with_dependencies_and_status() -> None:
    """A "service" the user made depend on things is mapped and gets a status."""
    from custom_components.homecmdb.services import derive_status

    cis = {
        c.ci_id: c
        for c in (
            _ci("photos", "service"),
            _ci("app", "application"),
            _ci("share", "service"),
            _ci("nas"),
            _ci("lonely", "service"),
        )
    }
    cis["app"].online = True
    cis["nas"].online = True
    rels = [
        _rel("photos", "depends_on", "app"),
        _rel("photos", "depends_on", "share"),
        _rel("share", "runs_on", "nas"),
    ]
    assert set(map_services(cis, rels)["photos"]) == {"app", "share", "nas"}
    assert "share" not in map_services(cis, rels)  # no "depends on" of its own
    derive_status(cis, rels)
    assert cis["photos"].online is True
    assert cis["share"].online is True
    assert cis["lonely"].online is None
    assert cis["app"].sources.get("online") is None  # its own status stays

    # Something it needs goes down: so does the service.
    cis["nas"].online = False
    derive_status(cis, rels)
    assert cis["share"].online is False
    assert cis["photos"].online is False
