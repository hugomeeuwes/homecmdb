"""Last seen, rediscover, private (random) MACs and cloud certificates."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.certs import local_host
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.rediscover import probe_addresses, probe_host

from .test_problems import MAC_A, _esp_device, _snapshot


async def _setup(hass: HomeAssistant, options=None):
    entry = MockConfigEntry(domain=DOMAIN, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_last_seen_from_home_assistant(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device only Home Assistant knows gets a last seen from its entities."""
    manager = (await _setup(hass)).runtime_data
    device = _esp_device(hass, MAC_A)
    entity = er.async_get(hass).async_get_or_create(
        "sensor", "esphome", "temp", device_id=device.id
    )
    hass.states.async_set(entity.entity_id, "21")
    reported = dt_util.utcnow()
    freezer.tick(timedelta(minutes=10))
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    assert ci.last_seen == reported.isoformat()
    assert ci.last_seen_source == "home_assistant"

    # Unavailable: the moment it went away.
    hass.states.async_set(entity.entity_id, "unavailable")
    gone = dt_util.utcnow()
    freezer.tick(timedelta(hours=2))
    manager.async_rebuild()
    ci = manager.cis[ci.ci_id]
    assert ci.last_seen == gone.isoformat()

    # A newer sighting on the network wins.
    manager.async_set_network(_snapshot(NetworkClient(mac=MAC_A, online=True)))
    ci = manager.cis[ci.ci_id]
    assert ci.last_seen == dt_util.utcnow().isoformat()
    assert ci.last_seen_source == "network"


async def test_random_macs_are_bundled_and_cleaned_up(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """One notice per class for private MACs; gone ones are forgotten soon."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    freezer.tick(timedelta(minutes=1))
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:01", online=True, hostname="phone_1a2b"),
            NetworkClient(mac="da:00:00:00:00:02", online=True, hostname="phone_3c4d"),
            NetworkClient(mac="d8:00:00:00:00:03", online=True, hostname="laptop-x"),
        )
    )
    problems = manager.problems
    freezer.tick(timedelta(minutes=6))
    problems.async_evaluate()
    news = {k: p for k, p in problems.problems.items() if p.rule == "new_device"}
    bundle = news["new_device:random_mac:client"]
    assert len(bundle.ci_ids) == 2
    assert bundle.details["count"] == 2 and bundle.details["random_mac"]
    # The fixed MAC keeps its own notice.
    assert len(news) == 2
    assert all(manager.cis[c].random_mac for c in bundle.ci_ids)

    # Confirmed: stays confirmed until another private address turns up.
    problems.async_ignore(bundle.key, "once")
    assert problems.problems[bundle.key].status != "open"
    freezer.tick(timedelta(minutes=5))
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:01", online=True),
            NetworkClient(mac="da:00:00:00:00:02", online=True),
            NetworkClient(mac="d8:00:00:00:00:03", online=True),
            NetworkClient(mac="da:00:00:00:00:04", online=True, hostname="Watch"),
        )
    )
    freezer.tick(timedelta(minutes=6))
    problems.async_evaluate()
    assert problems.problems[bundle.key].status == "open"
    assert len(problems.problems[bundle.key].ci_ids) == 3

    # Gone for more than transient_days (default 1): private ones are
    # forgotten, also when the clean-up setting only hides.
    ids = {
        i.address: c.ci_id
        for c in manager.cis.values()
        for i in c.interfaces
        if i.kind == "mac"
    }
    freezer.tick(timedelta(days=2))
    manager.async_set_network(_snapshot())
    assert ids["da:00:00:00:00:01"] not in manager.cis
    assert ids["d8:00:00:00:00:03"] in manager.cis
    problems.async_evaluate()
    assert "new_device:random_mac:client" not in problems.problems


def test_local_host() -> None:
    """Home addresses, internet addresses and names DNS has to decide."""
    assert local_host("192.168.1.5") is True
    assert local_host("fd00::1") is True
    assert local_host("8.8.8.8") is False
    assert local_host("nas.local") is True
    assert local_host("router.home.arpa") is True
    assert local_host("printer") is True
    assert local_host("home.nest.com") is None


async def test_cloud_certificate_is_not_reported(
    hass: HomeAssistant, monkeypatch
) -> None:
    """A manufacturer's web address on the internet is noted, not checked."""
    manager = (await _setup(hass)).runtime_data
    device = _esp_device(hass, MAC_A)
    from homeassistant.helpers import device_registry as dr

    dr.async_get(hass).async_update_device(
        device.id, configuration_url="https://home.nest.com/protect"
    )
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    checker = manager.certs

    async def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(2, 1, 6, "", ("142.250.1.1", port))]

    fetched = []

    async def fake_fetch(host, port):
        fetched.append(host)
        raise OSError("should not be called")

    monkeypatch.setattr(hass.loop, "getaddrinfo", fake_getaddrinfo)
    checker.fetch = fake_fetch
    await checker.async_check()
    await hass.async_block_till_done()
    assert checker.results[ci.ci_id]["managed"] == "cloud"
    assert not fetched
    assert f"certificate_expiring:{ci.ci_id}" not in manager.problems.problems

    # Entered by hand: always checked.
    manager.async_set_override(
        ci.ci_id, "configuration_url", "https://home.nest.com/protect"
    )
    await checker.async_check()
    assert fetched == ["home.nest.com"]


def test_probe_addresses() -> None:
    """IPv4 first, no link-local or junk."""
    assert probe_addresses(["fe80::1", "fd00::5", "192.168.1.5", "x"]) == [
        "192.168.1.5",
        "fd00::5",
    ]


async def test_probe_host(monkeypatch) -> None:
    """An open or refusing port means the host is there; silence does not."""
    from custom_components.homecmdb import rediscover

    answers = {}

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def fake_open(ip, port):
        what = answers.get((ip, port), "silent")
        if what == "open":
            return None, Writer()
        if what == "refused":
            raise ConnectionRefusedError
        raise TimeoutError

    monkeypatch.setattr(rediscover.asyncio, "open_connection", fake_open)
    answers[("192.168.1.5", 443)] = "open"
    assert await probe_host(["192.168.1.5"], timeout=0.1) == "192.168.1.5"
    answers.clear()
    answers[("192.168.1.6", 80)] = "refused"
    assert await probe_host(["192.168.1.5", "192.168.1.6"], timeout=0.1) == (
        "192.168.1.6"
    )
    answers.clear()
    assert await probe_host(["192.168.1.5"], timeout=0.1) is None


async def test_rediscover_command(hass: HomeAssistant, hass_ws_client) -> None:
    """The per-item button: sources read again, result returned."""
    manager = (await _setup(hass)).runtime_data
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/rediscover", "ci_id": ci.ci_id})
    result = (await client.receive_json())["result"]
    assert result["reachable"] is None  # no IP address known
    assert result["router_ok"] is None
    await client.send_json_auto_id({"type": "homecmdb/rediscover", "ci_id": "nope"})
    assert (await client.receive_json())["error"]["code"] == "not_found"


async def test_old_private_macs_do_not_come_back(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """An access point system goes on listing the addresses of long ago."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    old, used, fixed = "da:00:00:00:00:01", "da:00:00:00:00:02", "d8:00:00:00:00:03"

    def see(online: bool) -> set[str]:
        manager.async_set_network(
            _snapshot(
                NetworkClient(mac=old, online=False, hostname="phone_1a2b"),
                NetworkClient(mac=used, online=online, hostname="phone_3c4d"),
                NetworkClient(mac=fixed, online=False, hostname="laptop-x"),
            )
        )
        return {
            i.address
            for c in manager.cis.values()
            for i in c.interfaces
            if i.kind == "mac"
        }

    # Never seen online: only the device with a fixed MAC is an item.
    assert see(True) == {used, fixed}
    # Away for three hours: stays. After more than a day: gone for good.
    freezer.tick(timedelta(hours=3))
    assert see(False) == {used, fixed}
    freezer.tick(timedelta(days=2))
    assert see(False) == {fixed}
    assert see(False) == {fixed}
    # Back online: an item again. In use for five days, it may be away for
    # a few days, and what the user entered keeps it for good.
    assert see(True) == {used, fixed}
    freezer.tick(timedelta(days=5))
    see(True)
    freezer.tick(timedelta(days=3))
    assert see(False) == {used, fixed}
    freezer.tick(timedelta(days=3))
    assert see(False) == {fixed}
    see(True)
    phone = next(c for c in manager.cis.values() if c.random_mac)
    manager.async_set_overrides(phone.ci_id, {"name": "Phone of Sam"})
    freezer.tick(timedelta(days=20))
    assert see(False) == {used, fixed}


async def test_items_made_from_old_private_macs_go(hass: HomeAssistant) -> None:
    """Items that an earlier version made are cleaned up right away."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    now = "2026-01-01T00:00:00+00:00"
    plain = manager._new_record(now, mac="da:00:00:00:00:01", hostname="phone_1a2b")
    noted = manager._new_record(
        now, mac="da:00:00:00:00:02", overrides={"notes": "guest"}
    )
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:01", online=False),
            NetworkClient(mac="da:00:00:00:00:02", online=False),
        )
    )
    assert plain not in manager.cis
    assert noted in manager.cis
