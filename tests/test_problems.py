"""Tests for rule-based problem detection and ignoring problems."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.problems import EVENT_PROBLEM_OPENED

MAC_A = "00:11:22:00:00:01"
MAC_B = "00:11:22:00:00:02"


async def _setup(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _snapshot(*clients: NetworkClient) -> NetworkSnapshot:
    return NetworkSnapshot(
        router=RouterInfo(name="router"), clients={c.mac: c for c in clients}
    )


def _esp_device(hass: HomeAssistant, mac: str, name: str = "ESP"):
    src = MockConfigEntry(domain="esphome")
    src.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id,
        identifiers={("esphome", mac)},
        connections={(dr.CONNECTION_NETWORK_MAC, mac)},
        name=name,
    )


async def test_offline_after_grace_period(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device the router saw online becomes a problem after 15 minutes."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    events = async_capture_events(hass, EVENT_PROBLEM_OPENED)

    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    assert not manager.problems.problems
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    problem = manager.problems.problems[f"offline:{ci.ci_id}"]
    assert problem.details == {
        "source": "router",
        "sleepy": False,
        "grace_minutes": 15,
    }
    assert manager.problems.open_count == 1
    assert hass.states.get("sensor.homecmdb_open_problems").state == "1"
    assert events and events[0].data["names"] == ["ESP"]

    # Back online: the problem is gone.
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    assert not manager.problems.problems


async def test_offline_from_unavailable_entities(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Without router data, a device whose entities are all unavailable is offline."""
    manager = await _setup(hass)
    src = MockConfigEntry(domain="zha")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("zha", "plug")}, name="Plug"
    )
    entity = er.async_get(hass).async_get_or_create(
        "switch", "zha", "plug", config_entry=src, device_id=device.id
    )
    hass.states.async_set(entity.entity_id, STATE_UNAVAILABLE)
    manager.async_rebuild()
    manager.problems.async_evaluate()
    assert not manager.problems.problems

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    assert manager.problems.problems[f"offline:{ci.ci_id}"].details["source"] == (
        "home_assistant"
    )

    hass.states.async_set(entity.entity_id, "on")
    manager.problems.async_evaluate()
    assert not manager.problems.problems


async def test_new_device_only_after_baseline(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Devices already there at install are not reported as new."""
    manager = await _setup(hass)
    problems = manager.problems
    problems._baseline = (dt_util.utcnow() + timedelta(seconds=1)).isoformat()
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, online=True)))
    assert not problems.problems

    freezer.tick(timedelta(minutes=1))
    manager.async_set_network(
        _snapshot(
            NetworkClient(MAC_A, online=True),
            NetworkClient(MAC_B, ["192.168.1.66"], vendor="Tuya", online=True),
        )
    )
    # Not yet: it may still turn out to be a known device (grace period).
    assert not problems.problems
    freezer.tick(timedelta(minutes=6))
    problems.async_evaluate()
    (problem,) = problems.problems.values()
    assert problem.rule == "new_device"
    assert problem.severity == "info"
    # News, not a problem: not counted.
    assert problems.open_count == 0

    # "Known": ignore once. It stays ignored while the problem exists ...
    problems.async_ignore(problem.key, "once", "my new plug")
    assert problems.problems[problem.key].status == "ignored"
    assert problems.open_count == 0
    # ... and can be shown again.
    problems.async_unignore(problem.key)
    assert problems.problems[problem.key].status == "open"


def _conflict(manager, freezer: FrozenDateTimeFactory, *clients: NetworkClient):
    """Report clients twice, 21 minutes apart (past the conflict grace)."""
    manager.async_set_network(_snapshot(*clients))
    freezer.tick(timedelta(minutes=21))
    manager.async_set_network(_snapshot(*clients))


async def test_ip_conflict(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Two online devices with the same IP address are a conflict, after a grace."""
    manager = await _setup(hass)
    manager.async_set_network(
        _snapshot(
            NetworkClient(MAC_A, ["192.168.1.5"], online=True),
            NetworkClient(MAC_B, ["192.168.1.5"], online=True),
        )
    )
    assert not manager.problems.problems  # an old ARP entry may still linger
    freezer.tick(timedelta(minutes=21))
    manager.async_set_network(
        _snapshot(
            NetworkClient(MAC_A, ["192.168.1.5"], online=True),
            NetworkClient(MAC_B, ["192.168.1.5"], online=True),
        )
    )
    problem = manager.problems.problems["ip_conflict:192.168.1.5"]
    assert problem.severity == "error"
    assert len(problem.ci_ids) == 2
    assert problem.details["macs"] == [MAC_A, MAC_B]
    assert problem.details["same_device"] == []


async def test_stale_lease_is_no_conflict(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """An IP only in an old lease, while another device uses it, is not a conflict."""
    manager = await _setup(hass)
    current = NetworkClient(MAC_A)
    current.merge(ip="192.168.1.5", online=True, seen_in="arp")
    stale = NetworkClient(MAC_B)
    stale.merge(ip="192.168.1.9", online=True, seen_in="arp")
    stale.merge(ip="192.168.1.5", online=False, seen_in="dhcp")
    assert stale.online and stale.active_ips == ["192.168.1.9"]
    _conflict(manager, freezer, current, stale)
    # Only the notice that the address went to another device.
    (problem,) = manager.problems.problems.values()
    assert problem.rule == "ip_reused" and problem.severity == "warning"


async def test_ip_conflict_same_device_can_be_merged(
    hass: HomeAssistant, hass_ws_client, freezer: FrozenDateTimeFactory
) -> None:
    """A conflict between two faces of one device hints at merging, which solves it."""
    manager = await _setup(hass)
    _esp_device(hass, MAC_A, "Pixel")  # merging needs one Home Assistant device
    manager.async_rebuild()
    private_mac = "da:aa:aa:00:00:09"  # locally administered
    _conflict(
        manager,
        freezer,
        NetworkClient(MAC_A, ["192.168.1.5"], hostname="Pixel", online=True),
        NetworkClient(private_mac, ["192.168.1.5"], hostname="pixel", online=True),
    )
    problem = manager.problems.problems["ip_conflict:192.168.1.5"]
    assert problem.severity == "warning"
    assert problem.details["same_device"] == [
        "same_hostname",
        "merge_suggestion",
        "random_mac",
    ]

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/merge", "ci_ids": problem.ci_ids})
    msg = await client.receive_json()
    assert msg["success"], msg
    assert "ip_conflict:192.168.1.5" not in manager.problems.problems


async def test_exception_and_ignore_once(
    hass: HomeAssistant, hass_ws_client, freezer: FrozenDateTimeFactory
) -> None:
    """Exceptions hold per CI and rule; ignoring once ends when the problem ends."""
    manager = await _setup(hass)
    _esp_device(hass, MAC_A, "Garden light")
    _esp_device(hass, MAC_B, "Pump")
    manager.async_rebuild()
    online = _snapshot(
        NetworkClient(MAC_A, ["192.168.1.2"], online=True),
        NetworkClient(MAC_B, ["192.168.1.3"], online=True),
    )
    manager.async_set_network(online)
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"]), NetworkClient(MAC_B))
    )
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    keys = sorted(manager.problems.problems)
    assert len(keys) == 2

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "homecmdb/problems/ignore",
            "key": keys[0],
            "scope": "exception",
            "reason": "only on in summer",
            "until": "2099-01-01",
        }
    )
    msg = await client.receive_json()
    assert msg["success"]
    exception_id = msg["result"]["exception_id"]
    await client.send_json_auto_id(
        {"type": "homecmdb/problems/ignore", "key": keys[1], "scope": "once"}
    )
    assert (await client.receive_json())["success"]

    await client.send_json_auto_id({"type": "homecmdb/problems"})
    result = (await client.receive_json())["result"]
    status = {p["key"]: p["status"] for p in result["problems"]}
    assert status == {keys[0]: "exception", keys[1]: "ignored"}
    assert result["exceptions"][0]["reason"] == "only on in summer"
    assert manager.problems.open_count == 0

    # Both come back online and go offline again: only the exception holds.
    manager.async_set_network(online)
    assert not manager.problems.problems
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"]), NetworkClient(MAC_B))
    )
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    status = {k: p.status for k, p in manager.problems.problems.items()}
    assert status == {keys[0]: "exception", keys[1]: "open"}

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/delete_exception", "exception_id": exception_id}
    )
    assert (await client.receive_json())["success"]
    assert manager.problems.open_count == 2

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/ignore", "key": "nope", "scope": "once"}
    )
    assert not (await client.receive_json())["success"]


async def test_decisions_survive_restart(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Exceptions and the baseline are stored."""
    manager = await _setup(hass)
    _conflict(
        manager,
        freezer,
        NetworkClient(MAC_A, ["192.168.1.5"], online=True),
        NetworkClient(MAC_B, ["192.168.1.5"], online=True),
    )
    manager.problems.async_ignore("ip_conflict:192.168.1.5", "exception", "test")
    baseline = manager.problems._baseline
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    problems = entry.runtime_data.problems
    assert problems._baseline == baseline
    assert problems.exceptions[0]["reason"] == "test"


async def test_update_available_ignored_until_next_version(
    hass: HomeAssistant,
) -> None:
    """An update is a warning; ignoring it lasts until a newer version is offered."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    entity = er.async_get(hass).async_get_or_create(
        "update", "esphome", "fw", device_id=device.id
    )
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    attrs = {"installed_version": "1.0", "latest_version": "1.1", "title": "Firmware"}
    hass.states.async_set(entity.entity_id, "on", attrs)
    manager.problems.async_evaluate()

    key = f"update_available:{entity.entity_id}"
    problem = manager.problems.problems[key]
    assert problem.ci_ids == [ci.ci_id]
    assert problem.severity == "warning"
    assert problem.details["latest_version"] == "1.1"

    manager.problems.async_ignore(key, "version", "later")
    assert manager.problems.problems[key].status == "ignored"

    # Briefly unavailable (e.g. at startup): the decision stays.
    hass.states.async_set(entity.entity_id, "unavailable")
    manager.problems.async_evaluate()
    assert key not in manager.problems.problems
    hass.states.async_set(entity.entity_id, "on", attrs)
    manager.problems.async_evaluate()
    assert manager.problems.problems[key].status == "ignored"

    # A newer version is offered: the warning is back.
    hass.states.async_set(entity.entity_id, "on", {**attrs, "latest_version": "1.2"})
    manager.problems.async_evaluate()
    assert manager.problems.problems[key].status == "open"

    # Up to date: no problem.
    hass.states.async_set(entity.entity_id, "off", attrs)
    manager.problems.async_evaluate()
    assert key not in manager.problems.problems


async def test_history_and_rule_settings(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """Problems are logged open/closed; grace and rules come from the options."""
    entry = MockConfigEntry(domain=DOMAIN, options={"offline_grace": 5})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    freezer.tick(timedelta(minutes=6))  # grace set to 5 minutes
    manager.problems.async_evaluate()
    assert f"offline:{ci.ci_id}" in manager.problems.problems
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    entries = manager.problems.history.as_list(ci.ci_id)
    assert len(entries) == 1
    assert entries[0]["rule"] == "offline" and entries[0]["closed"]

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "homecmdb/problems/history", "ci_id": ci.ci_id}
    )
    msg = await client.receive_json()
    assert msg["success"] and msg["result"]["enabled"]
    assert msg["result"]["entries"][0]["names"] == ["ESP"]

    # Switching the rule off: no offline problem any more.
    hass.config_entries.async_update_entry(
        entry, options={"rules_disabled": ["offline"], "history_days": 0}
    )
    await hass.async_block_till_done()
    manager = entry.runtime_data
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    freezer.tick(timedelta(minutes=30))
    manager.problems.async_evaluate()
    assert not manager.problems.problems
    assert not manager.problems.history.enabled


async def test_battery_low(hass: HomeAssistant) -> None:
    """Battery sensors of any integration are listed; low ones are problems."""
    manager = await _setup(hass)
    ent_reg = er.async_get(hass)
    full = _esp_device(hass, MAC_A, "Full")
    empty = _esp_device(hass, MAC_B, "Empty")
    flag = _esp_device(hass, "00:11:22:00:00:03", "Flag")
    level_full = ent_reg.async_get_or_create("sensor", "zha", "b1", device_id=full.id)
    level_empty = ent_reg.async_get_or_create("sensor", "zha", "b2", device_id=empty.id)
    kind = ent_reg.async_get_or_create(
        "sensor", "battery_notes", "x_battery_type", device_id=empty.id
    )
    volts = ent_reg.async_get_or_create("sensor", "zha", "v", device_id=flag.id)
    low = ent_reg.async_get_or_create("binary_sensor", "hue", "low", device_id=flag.id)
    manager.async_rebuild()
    pct = {"device_class": "battery", "unit_of_measurement": "%"}
    hass.states.async_set(level_full.entity_id, "87", pct)
    hass.states.async_set(level_empty.entity_id, "4", pct)
    hass.states.async_set(kind.entity_id, "CR2032")
    hass.states.async_set(
        volts.entity_id, "2.9", {"device_class": "battery", "unit_of_measurement": "V"}
    )
    hass.states.async_set(low.entity_id, "on", {"device_class": "battery"})
    manager.problems.async_evaluate()

    by_name = {manager.cis[b["ci_id"]].name: b for b in manager.problems.batteries}
    assert by_name["Full"]["level"] == 87
    assert by_name["Empty"]["battery_type"] == "CR2032"
    assert by_name["Flag"]["level"] is None and by_name["Flag"]["low"] is True
    assert manager.cis[manager.problems.batteries[0]["ci_id"]].name == "Empty"

    battery = {
        manager.cis[p.ci_ids[0]].name: p
        for p in manager.problems.problems.values()
        if p.rule == "battery_low"
    }
    assert set(battery) == {"Empty", "Flag"}
    assert battery["Empty"].severity == "error"  # 4% <= 20 / 4
    assert battery["Flag"].severity == "warning"
    assert "batteries" in manager.problems.as_dict()


async def test_sleepy_devices_and_learned_outages(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Battery devices get a longer grace; outages a device recovers from teach."""
    manager = await _setup(hass)
    src = MockConfigEntry(domain="zha")
    src.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    sensor = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("zha", "door")}, name="Door"
    )
    battery = ent_reg.async_get_or_create(
        "sensor", "zha", "door_bat", config_entry=src, device_id=sensor.id
    )
    plug = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("zha", "plug")}, name="Plug"
    )
    switch = ent_reg.async_get_or_create(
        "switch", "zha", "plug", config_entry=src, device_id=plug.id
    )
    hass.states.async_set(
        battery.entity_id,
        STATE_UNAVAILABLE,
        {"device_class": "battery", "unit_of_measurement": "%"},
    )
    hass.states.async_set(switch.entity_id, STATE_UNAVAILABLE)
    manager.async_rebuild()
    manager.problems.async_evaluate()
    door = next(c for c in manager.cis.values() if c.ha_device_id == sensor.id)
    plug_ci = next(c for c in manager.cis.values() if c.ha_device_id == plug.id)

    freezer.tick(timedelta(minutes=30))
    manager.problems.async_evaluate()
    problems = manager.problems.problems
    assert f"offline:{plug_ci.ci_id}" in problems
    assert f"offline:{door.ci_id}" not in problems  # sleepy: 12 hours

    # The plug comes back by itself after 30 minutes, twice: that is learned.
    for _ in range(2):
        hass.states.async_set(switch.entity_id, "on")
        manager.problems.async_evaluate()
        hass.states.async_set(switch.entity_id, STATE_UNAVAILABLE)
        manager.problems.async_evaluate()
        freezer.tick(timedelta(minutes=30))
        manager.problems.async_evaluate()
    hass.states.async_set(switch.entity_id, "on")
    manager.problems.async_evaluate()
    hass.states.async_set(switch.entity_id, STATE_UNAVAILABLE)
    manager.problems.async_evaluate()
    freezer.tick(timedelta(minutes=40))
    manager.problems.async_evaluate()
    assert f"offline:{plug_ci.ci_id}" not in manager.problems.problems
    freezer.tick(timedelta(minutes=10))
    manager.problems.async_evaluate()
    assert f"offline:{plug_ci.ci_id}" in manager.problems.problems  # > 45 min

    freezer.tick(timedelta(hours=11))
    manager.problems.async_evaluate()
    problem = manager.problems.problems[f"offline:{door.ci_id}"]
    assert problem.details["sleepy"] and problem.details["grace_minutes"] == 720


async def test_schedules_and_maintenance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """Exceptions on a schedule or entity state; maintenance holds problems back."""
    from custom_components.homecmdb.problems import window_active

    await hass.config.async_set_time_zone("Europe/Amsterdam")
    # Monday 2026-12-14 23:30 local: inside 22:00-06:00 on Mondays.
    monday_night = dt_util.parse_datetime("2026-12-14T22:30:00+00:00")
    tuesday_early = dt_util.parse_datetime("2026-12-15T04:00:00+00:00")  # 05:00
    tuesday_day = dt_util.parse_datetime("2026-12-15T11:00:00+00:00")
    night = {"days": [0], "from": "22:00", "to": "06:00"}
    assert window_active(night, monday_night)
    assert window_active(night, tuesday_early)  # started on Monday
    assert not window_active(night, tuesday_day)
    assert not window_active(
        {"days": [1], "from": "22:00", "to": "06:00"}, tuesday_early
    )

    manager = await _setup(hass)
    _esp_device(hass, MAC_A)
    manager.async_rebuild()
    online = _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    offline = _snapshot(NetworkClient(MAC_A, ["192.168.1.2"]))
    manager.async_set_network(online)
    client = await hass_ws_client(hass)

    # Maintenance now for an hour: a device going offline is held back.
    await client.send_json_auto_id(
        {
            "type": "homecmdb/problems/maintenance/add",
            "name": "Router update",
            "start": (dt_util.utcnow() - timedelta(minutes=1)).isoformat(),
            "end": (dt_util.utcnow() + timedelta(hours=1)).isoformat(),
        }
    )
    assert (await client.receive_json())["success"]
    events = async_capture_events(hass, EVENT_PROBLEM_OPENED)
    manager.async_set_network(offline)
    freezer.tick(timedelta(minutes=20))
    manager.problems.async_evaluate()
    (problem,) = manager.problems.problems.values()
    assert problem.status == "maintenance" and problem.reason == "Router update"
    assert manager.problems.open_count == 0 and not events

    # After the window it opens (and the event fires).
    freezer.tick(timedelta(hours=1))
    manager.problems.async_evaluate()
    await hass.async_block_till_done()
    (problem,) = manager.problems.problems.values()
    assert problem.status == "open" and len(events) == 1
    assert manager.problems.maintenance == []  # expired windows go

    # An exception that only holds while a helper is on.
    hass.states.async_set("input_boolean.vakantie", "off")
    await client.send_json_auto_id(
        {
            "type": "homecmdb/problems/ignore",
            "key": problem.key,
            "scope": "exception",
            "entity_id": "input_boolean.vakantie",
            "state": "on",
        }
    )
    assert (await client.receive_json())["success"]
    assert manager.problems.problems[problem.key].status == "open"
    hass.states.async_set("input_boolean.vakantie", "on")
    manager.problems.async_evaluate()
    assert manager.problems.problems[problem.key].status == "exception"

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/maintenance/add", "from": "25:00", "to": "01:00"}
    )
    assert not (await client.receive_json())["success"]


async def test_investigate_with_and_without_ai(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """A checklist always; an AI's answer when one is chosen (read only)."""
    from homeassistant.core import ServiceCall, SupportsResponse

    manager = await _setup(hass)
    _esp_device(hass, MAC_A, "Kelder ESP")
    manager.async_rebuild()
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    client = await hass_ws_client(hass)
    freezer.tick(timedelta(minutes=16))
    manager.problems.async_evaluate()
    (key,) = manager.problems.problems

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key}
    )
    result = (await client.receive_json())["result"]
    assert result["runbook"] and "answer" not in result

    briefs: list[str] = []

    async def generate(call: ServiceCall):
        briefs.append(call.data["instructions"])
        return {"conversation_id": "x", "data": "Waarschijnlijk geen stroom."}

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    hass.states.async_set("ai_task.claude", "unknown", {"friendly_name": "Claude"})
    hass.states.async_set("conversation.home_assistant", "unknown")
    # Google Assistant SDK is not a language model: it rejects long questions.
    er.async_get(hass).async_get_or_create(
        "conversation", "google_assistant_sdk", "gassist", suggested_object_id="gassist"
    )
    hass.states.async_set("conversation.gassist", "unknown")
    await client.send_json_auto_id({"type": "homecmdb/ai/agents"})
    agents = (await client.receive_json())["result"]["agents"]
    assert [a["entity_id"] for a in agents] == ["ai_task.claude"]

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key, "agent": "ai_task.claude"}
    )
    result = (await client.receive_json())["result"]
    assert result["answer"] == "Waarschijnlijk geen stroom."
    assert "Kelder ESP" in briefs[0] and "192.168.1.2" in briefs[0]
    assert "offline" in briefs[0]

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key, "agent": "light.x"}
    )
    assert not (await client.receive_json())["success"]


async def test_investigate_falls_back_and_explains(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """A failing AI Task falls back to the same integration's conversation
    agent; when all fail, the error says why (not "unknown error")."""
    from homeassistant.core import ServiceCall, SupportsResponse
    from homeassistant.helpers import entity_registry as er

    manager = await _setup(hass)
    _esp_device(hass, MAC_A, "Kelder ESP")
    manager.async_rebuild()
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    client = await hass_ws_client(hass)
    freezer.tick(timedelta(minutes=16))
    manager.problems.async_evaluate()
    (key,) = manager.problems.problems

    class SdkError(Exception):
        pass

    async def generate(call: ServiceCall):
        raise SdkError("quota exceeded")

    answers = {"conversation": "Kijk naar de stroom."}

    async def process(call: ServiceCall):
        if answers["conversation"] is None:
            raise SdkError()
        return {
            "response": {
                "response_type": "action_done",
                "speech": {"plain": {"speech": answers["conversation"]}},
            }
        }

    hass.services.async_register(
        "ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register(
        "conversation", "process", process, supports_response=SupportsResponse.ONLY
    )
    entry = MockConfigEntry(domain="google_generative_ai_conversation")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for domain in ("ai_task", "conversation"):
        registry.async_get_or_create(
            domain, "google", "g", config_entry=entry, suggested_object_id="google"
        )
        hass.states.async_set(f"{domain}.google", "unknown")

    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key, "agent": "ai_task.google"}
    )
    result = (await client.receive_json())["result"]
    assert result["answer"] == "Kijk naar de stroom."
    assert result["agent"] == "conversation.google"

    answers["conversation"] = None
    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key, "agent": "ai_task.google"}
    )
    reply = await client.receive_json()
    assert not reply["success"]
    assert "quota exceeded" in reply["error"]["message"]
    assert "SdkError" in reply["error"]["message"]


async def test_llm_api_tools(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """The read-only LLM API lists problems and finds devices."""
    from homeassistant.helpers import llm

    manager = await _setup(hass)
    _esp_device(hass, MAC_A, "Kelder ESP")
    manager.async_rebuild()
    manager.async_set_network(
        _snapshot(NetworkClient(MAC_A, ["192.168.1.2"], online=True))
    )
    manager.async_set_network(_snapshot(NetworkClient(MAC_A, ["192.168.1.2"])))
    freezer.tick(timedelta(minutes=16))
    manager.problems.async_evaluate()
    (key,) = manager.problems.problems

    apis = {a.id: a for a in llm.async_get_apis(hass)}
    assert "homecmdb" in apis
    context = llm.LLMContext(
        platform="test",
        context=None,
        language="en",
        assistant=None,
        device_id=None,
    )
    instance = await llm.async_get_api(hass, "homecmdb", context)
    tools = {t.name: t for t in instance.tools}

    async def call(name, args):
        # (APIInstance.async_call_tool also writes a conversation trace.)
        assert tools[name].integration == "homecmdb"
        result = await tools[name].async_call(hass, llm.ToolInput(name, args), context)
        assert isinstance(result, llm.ToolResult)
        return result.data

    assert set(tools) == {
        "homecmdb_list_problems",
        "homecmdb_investigate_problem",
        "homecmdb_find_devices",
        "homecmdb_get_device",
    }
    result = await call("homecmdb_list_problems", {"device": "kelder"})
    assert result["count"] == 1 and result["problems"][0]["key"] == key
    result = await call("homecmdb_investigate_problem", {"key": key})
    assert "Kelder ESP" in result["context"] and result["checks"]
    result = await call("homecmdb_find_devices", {"query": "192.168.1.2"})
    (device,) = result["devices"]
    result = await call("homecmdb_get_device", {"id": device["id"]})
    assert result["name"] == "Kelder ESP" and result["problems"]

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "homecmdb/problems/investigate", "key": key}
    )
    assert "Kelder ESP" in (await client.receive_json())["result"]["brief"]
