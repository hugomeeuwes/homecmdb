"""v0.55.1: devices beyond the WAN (provider gateways) are not new devices."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.adapters.base import (
    NetworkSnapshot,
    RouterInfo,
    mark_upstream,
)
from custom_components.homecmdb.adapters.opnsense import upstream_interfaces

from .test_v054 import _setup

LAN_MAC = "00:11:22:33:44:01"
TV_MAC = "00:11:22:33:44:02"


def test_upstream_interfaces_generic() -> None:
    """WAN by gateway, by id or by name; LAN interfaces never."""
    interfaces = [
        {"identifier": "wan", "description": "WAN", "device": "igb0"},
        {"identifier": "lan", "description": "LAN", "device": "igb1"},
        {
            "identifier": "opt1",
            "description": "TV",
            "device": "vlan0.4",
            "gateways": ["10.0.0.1"],
        },
        {"identifier": "opt2", "description": "Wan_Backup", "device": "igb2"},
        {"identifier": "opt3", "description": "Guests", "device": "igb3"},
    ]
    names = {n.lower() for n in upstream_interfaces(interfaces, [])}
    assert {"wan", "igb0", "tv", "vlan0.4", "opt1", "wan_backup", "igb2"} <= names
    assert not names & {"lan", "igb1", "guests", "opt3", "igb3"}


def test_mark_upstream_by_interface_and_gateway() -> None:
    router = RouterInfo(
        name="r", upstream_interfaces=["WAN_TV"], wan={"gateway": "203.0.113.1"}
    )
    tv = NetworkClient(TV_MAC, ips=["10.1.2.1"], interface="wan_tv")
    gw = NetworkClient("00:11:22:33:44:03", ips=["203.0.113.1"], interface="WAN")
    lan = NetworkClient(LAN_MAC, ips=["192.168.1.5"], interface="LAN")
    own = NetworkClient("00:11:22:33:44:04", interface="WAN_TV", own=True)
    mark_upstream(router, {c.mac: c for c in (tv, gw, lan, own)})
    assert tv.upstream and gw.upstream
    assert not lan.upstream and not own.upstream


async def test_upstream_device_is_not_news(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    manager = await _setup(hass)
    freezer.tick(timedelta(minutes=1))
    tv = NetworkClient(TV_MAC, ips=["10.1.2.1"], interface="WAN_TV", online=True)
    tv.upstream = True
    lan = NetworkClient(LAN_MAC, ips=["192.168.1.5"], interface="LAN", online=True)
    manager.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="router"), clients={TV_MAC: tv, LAN_MAC: lan}
        )
    )
    freezer.tick(timedelta(minutes=10))
    manager.problems.async_evaluate()
    news = [p for p in manager.problems.problems.values() if p.rule == "new_device"]
    flagged = {ci_id for p in news for ci_id in p.ci_ids}
    by_mac = {
        i.address: ci
        for ci in manager.cis.values()
        for i in ci.interfaces
        if i.kind == "mac"
    }
    assert by_mac[TV_MAC].upstream
    assert not by_mac[LAN_MAC].upstream
    assert by_mac[LAN_MAC].ci_id in flagged
    assert by_mac[TV_MAC].ci_id not in flagged
