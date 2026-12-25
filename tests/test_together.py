"""Merge suggestions from devices that go online and offline together."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.together import Timeline, find_pairs

DAY = 86400
END = 10.0 * DAY
MAC = "aa:bb:cc:00:00:01"


@pytest.fixture
def mock_frontend(recorder_mock, hass: HomeAssistant):
    """The recorder must be there before the other fixtures."""
    hass.config.components.update({"frontend", "panel_custom"})


def _trips(hours: list[float], days: int = 8, shift: float = 0) -> Timeline:
    """Online at the first hour of each pair, offline at the second."""
    line: Timeline = [(0.0, False)]
    for day in range(days):
        for n, hour in enumerate(hours):
            # A little different every day, as in real life.
            line.append((day * DAY + (hour + day * 0.21) * 3600 + shift, n % 2 == 0))
    return line


def test_pair_is_found_and_not_swapped() -> None:
    """Two devices of one brand, each with its own rhythm."""
    ha = {"car-a": _trips([7, 9]), "car-b": _trips([12, 16])}
    net = {
        "net-b": _trips([12, 16], shift=90),
        "net-a": _trips([7, 9], shift=-60),
        "always": [(0.0, True)],
    }
    found = {(a, b): (count, days) for a, b, count, days in find_pairs(ha, net, END)}
    assert set(found) == {("car-a", "net-a"), ("car-b", "net-b")}
    assert found["car-a", "net-a"] == (16, 8)


def test_no_guess() -> None:
    """Too little proof, several candidates or no match: nothing."""
    car = {"car": _trips([7, 9])}
    assert not find_pairs({"car": _trips([7, 9], days=3)}, {"n": _trips([7, 9])}, END)
    # Two network devices with the same rhythm, or two cars for one of them.
    twins = {"n1": _trips([7, 9]), "n2": _trips([7, 9], shift=30)}
    assert not find_pairs(car, twins, END)
    assert not find_pairs(twins, {"n": _trips([7, 9])}, END)
    # Online at about the same time, but the moments differ.
    assert not find_pairs(car, {"n": _trips([7, 9], shift=900)}, END)
    # Opposite: one goes away when the other comes.
    away = [(t, not on) for t, on in _trips([7, 9])]
    assert not find_pairs(car, {"n": away}, END)


def test_restarts_do_not_count() -> None:
    """Many devices that drop out together are an outage."""
    ha = {f"h{i}": _trips([7, 9], shift=i) for i in range(6)}
    net = {"n": _trips([7, 9])}
    assert not find_pairs(ha, net, END)


async def test_suggestion_from_history(hass: HomeAssistant) -> None:
    """From the recorder to a suggestion, until it is dismissed."""
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    cloud = MockConfigEntry(domain="somecloud")
    cloud.add_to_hass(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=cloud.entry_id,
        identifiers={("somecloud", "1")},
        name="Camera",
        manufacturer="Acme",
    )
    online = ent_reg.async_get_or_create(
        "binary_sensor",
        "somecloud",
        "online",
        config_entry=cloud,
        device_id=device.id,
        original_device_class="connectivity",
    ).entity_id
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    client = NetworkClient(MAC, ["192.168.1.9"], hostname="cam-1", online=True)
    manager.async_set_network(
        NetworkSnapshot(router=RouterInfo(name="router"), clients={MAC: client})
    )
    tracker = "device_tracker.cam_1"
    start = dt_util.utcnow() - timedelta(days=9)
    for day in range(8):
        for hour, on in ((1 + day * 0.2, True), (3 + day * 0.2, False)):
            at = (start + timedelta(days=day, hours=hour)).timestamp()
            hass.states.async_set(online, "on" if on else "off", timestamp=at)
            hass.states.async_set(
                tracker,
                "home" if on else "not_home",
                {"mac": MAC.upper().replace(":", "-")},
                timestamp=at + 40,
            )
    await async_wait_recording_done(hass)

    await manager.together.async_check()
    camera = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    network = next(c for c in manager.cis.values() if c.hostname == "cam-1")
    [found] = manager.suggestions
    assert (found.ci_a, found.ci_b) == (camera.ci_id, network.ci_id)
    assert found.reason == "online_together"
    assert found.detail["count"] >= 14 and found.detail["days"] >= 7

    manager.async_dismiss(camera.ci_id, network.ci_id)
    assert not manager.suggestions
    await manager.together.async_check()
    assert not manager.suggestions
    # A failing database never stops the inventory.
    with patch.object(type(manager.together), "_find", side_effect=OSError):
        await manager.together.async_check()
