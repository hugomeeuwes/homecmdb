"""Tests for merge suggestions from network, connection and id evidence."""

import time

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.duplicates import (
    _same_disk,
    configured_hosts,
    container_key,
    container_kind,
)
from custom_components.homecmdb.models import ConfigurationItem
from custom_components.homecmdb.reconcile import Fragment, reconcile

from .test_docker import DOCKER, _mock_docker

VENDOR_ID = "bf0123456789abcdefgh"


def _suggested(frags: list[Fragment]) -> dict[frozenset[str], str]:
    result = reconcile(frags, set(), set())
    assert all(len(g) == 1 for g in result.groups)  # never merged by itself
    return {frozenset((a, b)): r for a, b, r in result.suggestions}


def test_zigbee_address_made_from_mac() -> None:
    """ff:fe in the middle of a known MAC, in ZHA and Zigbee2MQTT form."""
    wifi = Fragment("w", "x", ["shelly"], connections={("mac", "7c:00:00:0a:0b:0c")})
    zha = Fragment(
        "z", "y", ["zha"], connections={("zigbee", "7c:00:00:ff:fe:0a:0b:0c")}
    )
    z2m = Fragment(
        "m", "q", ["mqtt"], identifiers={("mqtt", "zigbee2mqtt_0x7e0000fffe0a0b0c")}
    )
    other = Fragment(
        "o", "o", ["zha"], connections={("zigbee", "7c:00:00:ff:fe:0a:0b:0d")}
    )
    found = _suggested([wifi, zha, z2m, other])
    assert found[frozenset("wz")] == found[frozenset("wm")] == "zigbee_mac"
    assert not any("o" in p for p in found)


def test_vendor_id_behind_prefix() -> None:
    """local_<id> and <id>; not within one integration, not for short ids."""
    frags = [
        Fragment("a", "A", ["tuya"], identifiers={("tuya", VENDOR_ID)}),
        Fragment("b", "B", ["localtuya"], identifiers={("lt", f"local_{VENDOR_ID}")}),
        Fragment("c", "C", ["tuya"], identifiers={("tuya", f"sub_{VENDOR_ID}")}),
        Fragment("d", "D", ["x"], identifiers={("x", "device_1")}),
        Fragment("e", "E", ["y"], identifiers={("y", "1")}),
    ]
    found = _suggested(frags)
    assert found[frozenset("ab")] == "vendor_id"
    assert frozenset("ac") not in found and frozenset("de") not in found
    # Dismissed: stays away.
    assert not reconcile(frags[:2], set(), {("a", "b")}).suggestions


def test_model_only_when_unambiguous() -> None:
    """Same maker and model, or a host name that is the model."""

    def ha(ci_id: str, domain: str, model: str, **kw) -> Fragment:
        return Fragment(ci_id, ci_id, [domain], "Acme Inc", model=model, **kw)

    def net(ci_id: str, name: str) -> Fragment:
        mac = f"02:00:00:00:{ord(ci_id):02x}:00"
        return Fragment(ci_id, name, connections={("mac", mac)}, network_only=True)

    pair_ = [ha("a", "app", "AB-123"), ha("b", "cloud", "ab 123")]
    assert _suggested(pair_) == {frozenset("ab"): "same_model"}
    assert not _suggested([*pair_, ha("c", "third", "AB123")])
    # Two bulbs of one model, each with its own radio address.
    assert not _suggested(
        [
            ha("a", "hue", "AB1234", connections={("zigbee", "a")}),
            ha("b", "zha", "AB1234", connections={("zigbee", "b")}),
        ]
    )
    speaker = ha("s", "cast", "Smart Speaker")
    assert _suggested([speaker, net("n", "smart-speaker")]) == {
        frozenset("sn"): "host_model"
    }
    assert not _suggested(
        [speaker, net("n", "smart-speaker"), net("m", "smart-speaker-2")]
    )
    assert not _suggested(
        [speaker, ha("t", "cast", "Smart Speaker"), net("n", "smart-speaker")]
    )


def test_configured_hosts() -> None:
    """One address per entry, or a table per device id; never the internet."""
    table = {
        "host": "192.168.1.2",
        "devices": {
            VENDOR_ID: {"host": "192.168.1.32"},
            "bfother0000000000000": {"host": "192.168.1.33"},
        },
    }
    assert configured_hosts([table], [f"local_{VENDOR_ID}"], False) == {"192.168.1.32"}
    assert configured_hosts([{}, {"host": "192.168.1.4"}], ["x"], True) == {
        "192.168.1.4"
    }
    assert configured_hosts([{"host": "192.168.1.4"}], ["x"], False) == set()
    assert configured_hosts([{"host": "www.example.com"}], ["x"], True) == set()


def _ci(name: str, **kw) -> ConfigurationItem:
    return ConfigurationItem("x", name, kw.pop("ci_class", "hardware"), "", **kw)


def test_container_and_disk_names() -> None:
    """The kind must be known; disks match on serial, else model and device."""
    assert container_key(_ci("Container web")) == ("container", "web")
    assert container_key(_ci("Compose web")) == ("stack", "web")
    assert container_key(_ci("web", manufacturer="Docker")) == ("container", "web")
    assert container_key(_ci("web")) is None
    disk = _ci("d", model="ACME DISK", storage={"device": "/dev/sda"})
    assert _same_disk(_ci("ACME DISK (sda1)"), "", disk)
    assert not _same_disk(_ci("ACME DISK (sdb1)"), "", disk)
    assert not _same_disk(_ci("Files on sda1"), "", disk)
    disk.serial_number = "WD-ABC123"
    assert _same_disk(_ci("d"), "atawdabc123", disk)
    assert not _same_disk(_ci("ACME DISK (sda1)"), "atawdxyz", disk)


def test_container_kind_needs_two_signs() -> None:
    """A container or project of any integration, but not Docker itself."""
    ident = {("nas", "id1:container:web")}
    assert container_kind(ident, "web", "Docker", "nginx:latest") == "container"
    project = {("nas", "id1:compose_project:my-container")}
    assert container_kind(project, "x", "Docker Compose", None) == "stack"
    assert container_kind({("a", "b")}, "Container web", "Docker", None) == "container"
    assert container_kind({("a", "b")}, "Docker", "Docker", "Docker Engine") is None
    assert container_kind({("a", "b")}, "Container green", "City", "Bin") is None


async def test_address_in_settings(hass: HomeAssistant) -> None:
    """An integration set up with the IP address of a network-only device."""
    reg = dr.async_get(hass)

    def device(domain: str, ident: str, **entry):
        source = MockConfigEntry(domain=domain, **entry)
        source.add_to_hass(hass)
        return reg.async_get_or_create(
            config_entry_id=source.entry_id, identifiers={(domain, ident)}, name=ident
        )

    ping = device("ping", "P", options={"host": "192.168.1.50"})
    gone = device("alarm", "Q", data={"host": "192.168.1.51"})
    lamp = device(
        "localtuya",
        f"local_{VENDOR_ID}",
        data={"devices": {VENDOR_ID: {"host": "192.168.1.52"}}},
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    assert inv.suggestions == []
    inv.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="fw"),
            clients={
                mac: NetworkClient(mac=mac, ips=[ip], hostname="wlan0", online=online)
                for mac, ip, online in (
                    ("aa:aa:aa:00:10:01", "192.168.1.50", True),
                    ("aa:aa:aa:00:20:02", "192.168.1.51", False),
                    ("aa:aa:aa:00:30:03", "192.168.1.52", True),
                )
            },
        )
    )
    by_ip = {ip: c.ci_id for c in inv.cis.values() for ip in c.ip_addresses}
    of = {d: c.ci_id for c in inv.cis.values() for d in c.ha_device_ids}
    found = {frozenset((s.ci_a, s.ci_b)): s.reason for s in inv.suggestions}
    assert found == {
        frozenset((of[ping.id], by_ip["192.168.1.50"])): "host_address",
        frozenset((of[lamp.id], by_ip["192.168.1.52"])): "host_address",
    }
    assert of[gone.id]
    inv.async_dismiss(of[ping.id], by_ip["192.168.1.50"])
    inv.async_merge([of[lamp.id], by_ip["192.168.1.52"]])
    assert inv.suggestions == []
    assert inv.cis[of[lamp.id]].ip_addresses == ["192.168.1.52"]


async def test_container_seen_twice(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Containers and projects of an integration: suggest, merge, split."""
    reg = dr.async_get(hass)
    source = MockConfigEntry(domain="nas")
    source.add_to_hass(hass)

    def device(name: str, via: str | None = None, url: str | None = None):
        return reg.async_get_or_create(
            config_entry_id=source.entry_id,
            identifiers={("nas", name)},
            name=name,
            manufacturer="Docker" if name.startswith("C") else None,
            configuration_url=url,
            **({"via_device": ("nas", via)} if via else {}),
        )

    nas = device("NAS", url="http://192.168.100.5")
    project = device("Compose immich", "NAS")
    server = device("Container immich_server", "Compose immich")
    device("Container unknown", "NAS")
    # The same name on another machine.
    device("Other NAS", url="http://192.168.100.77")
    device("Container immich_postgres", "Other NAS")
    _mock_docker(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [DOCKER]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data

    def ci(device_id: str) -> ConfigurationItem:
        return next(c for c in inv.cis.values() if device_id in c.ha_device_ids)

    assert {(s.ci_a, inv.cis[s.ci_b].name, s.reason) for s in inv.suggestions} == {
        (ci(server.id).ci_id, "immich_server", "same_container"),
        (ci(project.id).ci_id, "immich", "same_container"),
    }
    # The right class from the start, on both sides.
    assert ci(server.id).ci_class == "container"
    assert ci(project.id).ci_class == "application"
    assert all(
        inv.cis[s.ci_a].ci_class == inv.cis[s.ci_b].ci_class for s in inv.suggestions
    )
    made = {inv.cis[s.ci_b].name: s.ci_b for s in inv.suggestions}
    inv.async_set_override(made["immich_server"], "notes", "photos")
    # A relation the user made on the connection's item survives the merge.
    inv.async_add_relation(made["immich_server"], "depends_on", ci(nas.id).ci_id)

    count = len(inv.cis)
    merged = inv.async_merge([made["immich_server"], ci(server.id).ci_id])
    assert merged == ci(server.id).ci_id
    inv.async_merge([ci(project.id).ci_id, made["immich"]])
    assert inv.suggestions == [] and len(inv.cis) == count - 2
    item = inv.cis[merged]
    assert item.ci_class == "container" and item.firmware == "v1.120.0"
    assert item.container["ports"] == [2283] and item.online is True
    assert item.notes == "photos"
    assert {m.record_id for m in item.members} == {merged, made["immich_server"]}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    assert (merged, "part_of", ci(project.id).ci_id) in rels
    assert (merged, "depends_on", ci(nas.id).ci_id) in rels
    assert all(a in inv.cis and b in inv.cis for a, _, b in rels)

    # Kept after a reload, and undone with "split" without a new suggestion.
    await inv.async_flush()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    assert made["immich_server"] not in inv.cis
    inv.async_split(merged, made["immich_server"])
    assert made["immich_server"] in inv.cis
    assert inv.cis[merged].container == {} and inv.suggestions == []


def test_many_items_stay_fast() -> None:
    """No comparison of every pair (it once blocked HA on a Raspberry Pi)."""
    frags = [
        Fragment(
            f"r{i}",
            f"Device {i}",
            [f"d{i % 7}"],
            "Acme",
            {("mac", f"02:00:00:{i >> 8:02x}:{i & 255:02x}:00")},
            {("x", f"local_{i:012d}")},
            model=f"AB{i % 50}",
        )
        for i in range(2000)
    ]
    start = time.perf_counter()
    reconcile(frags, set(), set())
    assert time.perf_counter() - start < 10
