"""Tests for the read-only REST API."""

from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.adapters import NetworkClient
from custom_components.homecmdb.const import CONF_API_ENABLED, DOMAIN

from .test_problems import MAC_A, MAC_B, _esp_device, _snapshot


async def _setup(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_api_cis_and_changes(hass: HomeAssistant, hass_client) -> None:
    """Full list, changes since a time, removed items and paging."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    device = _esp_device(hass, MAC_A)
    manager.async_set_network(
        _snapshot(
            NetworkClient(MAC_A, ["192.168.1.2"], online=True),
            NetworkClient(MAC_B, ["192.168.1.3"], online=True),
        )
    )
    manager.async_rebuild()
    esp = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    other = next(
        c for c in manager.cis.values() if any(i.address == MAC_B for i in c.interfaces)
    )
    now = dt_util.utcnow()
    old = (now - timedelta(days=3)).isoformat()
    for ci in manager.cis.values():
        ci.first_seen = old
    log = manager.changes
    log.entries = [
        {"ts": old, "ci_id": other.ci_id, "name": "x", "field": "name"},
        {
            "ts": (now - timedelta(hours=2)).isoformat(),
            "ci_id": esp.ci_id,
            "name": esp.name,
            "field": "ip",
            "old": ["192.168.1.9"],
            "new": ["192.168.1.2"],
        },
        {
            "ts": (now - timedelta(hours=1)).isoformat(),
            "ci_id": "ci_gone",
            "name": "Oude printer",
            "field": "exists",
            "old": True,
            "new": False,
        },
    ]
    client = await hass_client()

    resp = await client.get("/api/homecmdb/v1")
    assert resp.status == 200
    index = await resp.json()
    assert index["api_version"] == 1 and index["counts"]["cis"] == len(manager.cis)

    resp = await client.get("/api/homecmdb/v1/cis")
    body = await resp.json()
    assert body["full"] is True and len(body["cis"]) == len(manager.cis)

    since = (now - timedelta(days=1)).isoformat()
    resp = await client.get("/api/homecmdb/v1/cis", params={"since": since})
    body = await resp.json()
    assert body["full"] is False
    assert [c["ci_id"] for c in body["cis"]] == [esp.ci_id]
    assert body["deleted"] == ["ci_gone"]

    # Before the history starts, the answer is a full list.
    resp = await client.get("/api/homecmdb/v1/cis", params={"since": "2001-01-01"})
    assert (await resp.json())["full"] is True

    resp = await client.get("/api/homecmdb/v1/cis", params={"since": "gisteren"})
    assert resp.status == 400

    resp = await client.get(f"/api/homecmdb/v1/cis/{esp.ci_id}")
    one = await resp.json()
    assert one["ci"]["ci_id"] == esp.ci_id and one["changes"][0]["field"] == "ip"
    assert (await client.get("/api/homecmdb/v1/cis/ci_nope")).status == 404

    resp = await client.get("/api/homecmdb/v1/changes", params={"limit": "2"})
    page = await resp.json()
    assert [e["field"] for e in page["entries"]] == ["name", "ip"]
    resp = await client.get(
        "/api/homecmdb/v1/changes", params={"since": page["next"], "limit": "2"}
    )
    page = await resp.json()
    assert [e["ci_id"] for e in page["entries"]] == ["ci_gone"]
    assert page["next"] is None

    resp = await client.get("/api/homecmdb/v1/relationships")
    assert "relationships" in await resp.json()
    resp = await client.get("/api/homecmdb/v1/problems")
    assert isinstance((await resp.json())["problems"], list)


async def test_api_access(
    hass: HomeAssistant, hass_client, hass_client_no_auth, hass_read_only_access_token
) -> None:
    """Token required, administrators only, and the module switch works."""
    entry = await _setup(hass)
    assert (await (await hass_client_no_auth()).get("/api/homecmdb/v1")).status == 401
    read_only = await hass_client(access_token=hass_read_only_access_token)
    assert (await read_only.get("/api/homecmdb/v1/cis")).status == 403

    hass.config_entries.async_update_entry(entry, options={CONF_API_ENABLED: False})
    await hass.async_block_till_done()
    client = await hass_client()
    assert (await client.get("/api/homecmdb/v1/cis")).status == 404
