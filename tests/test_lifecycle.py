"""Tests for purchase / warranty / manual data per CI."""

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.homecmdb.export import CI_COLUMNS, build_sheets
from custom_components.homecmdb.manuals import docs_dir, manuals_dir, safe_name

from .test_problems import MAC_A, _esp_device, _setup


async def test_lifecycle_fields_and_rules(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    """Dates and price are checked; warranty and end of life become problems."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    ci = next(c for c in manager.cis.values() if c.ha_device_id == device.id)
    client = await hass_ws_client(hass)
    today = dt_util.now().date()

    async def send(values):
        await client.send_json_auto_id(
            {"type": "homecmdb/set_overrides", "ci_id": ci.ci_id, "values": values}
        )
        return await client.receive_json()

    assert not (await send({"warranty_until": "31-12-2026"}))["success"]
    assert not (await send({"purchase_price": "veel"}))["success"]
    assert not (await send({"manual_url": "file:///x"}))["success"]
    assert not (await send({"manual_file": "x.pdf"}))["success"]
    result = await send(
        {
            "purchase_date": "2025-01-02",
            "purchased_from": "Coolblue",
            "purchase_price": "19,95",
            "warranty_until": (today + timedelta(days=10)).isoformat(),
            "end_of_life": (today + timedelta(days=400)).isoformat(),
            "manual_url": "https://example.com/manual.pdf",
            "notes": "Kassabon in la",
        }
    )
    assert result["success"]
    ci = manager.cis[ci.ci_id]
    assert ci.purchase_price == 19.95
    assert ci.purchased_from == "Coolblue"

    rules = {p.rule: p for p in manager.problems.problems.values()}
    assert rules["warranty_expiring"].severity == "warning"
    assert rules["warranty_expiring"].details["days"] == 10
    assert "end_of_life" not in rules

    # Export carries the new columns.
    sheet = build_sheets(manager)[0]
    row = next(r for r in sheet[2] if r[0] == ci.ci_id)
    assert row[CI_COLUMNS.index("purchased_from")] == "Coolblue"

    # Just expired: info for a while, then gone. End of life stays once reached.
    await send({"end_of_life": (today - timedelta(days=1)).isoformat()})
    freezer.tick(timedelta(days=15))
    manager.problems.async_evaluate()
    rules = {p.rule: p for p in manager.problems.problems.values()}
    assert rules["warranty_expiring"].severity == "info"
    assert rules["end_of_life"].severity == "warning"
    freezer.tick(timedelta(days=40))
    manager.problems.async_evaluate()
    rules = {p.rule for p in manager.problems.problems.values()}
    assert "warranty_expiring" not in rules
    assert "end_of_life" in rules


async def test_manual_upload(hass: HomeAssistant, hass_client) -> None:
    """A manual is stored per CI, served with login, and removed on clear."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    ci_id = next(c for c in manager.cis.values() if c.ha_device_id == device.id).ci_id
    client = await hass_client()

    resp = await client.post(
        f"/api/homecmdb/manual/{ci_id}", params={"name": "evil.exe"}, data=b"x"
    )
    assert resp.status == 400
    resp = await client.post(
        f"/api/homecmdb/manual/{ci_id}",
        params={"name": "Hand leiding.PDF"},
        data=b"%PDF-1.4 test",
    )
    assert resp.status == 200
    name = (await resp.json())["manual_file"]
    assert name == "Hand leiding.pdf"
    assert manager.cis[ci_id].manual_file == name

    resp = await client.get(f"/api/homecmdb/manual/{ci_id}/{name}")
    assert resp.status == 200
    assert await resp.read() == b"%PDF-1.4 test"
    assert resp.headers["Content-Type"] == "application/pdf"
    resp = await client.get(f"/api/homecmdb/manual/{ci_id}/secrets.yaml")
    assert resp.status == 404

    manager.async_set_overrides(ci_id, {"manual_file": None})
    await hass.async_block_till_done()
    assert manager.cis[ci_id].manual_file is None
    assert not (manuals_dir(hass) / ci_id).exists()


async def test_invoice_upload(hass: HomeAssistant, hass_client) -> None:
    """An invoice is stored next to the manual, separately, and cleared alone."""
    manager = await _setup(hass)
    device = _esp_device(hass, MAC_A)
    manager.async_rebuild()
    ci_id = next(c for c in manager.cis.values() if c.ha_device_id == device.id).ci_id
    client = await hass_client()

    resp = await client.post(
        f"/api/homecmdb/manual/{ci_id}", params={"name": "m.pdf"}, data=b"manual"
    )
    assert resp.status == 200
    resp = await client.post(
        f"/api/homecmdb/invoice/{ci_id}", params={"name": "Bon.JPG"}, data=b"bon"
    )
    assert resp.status == 200
    assert (await resp.json())["invoice_file"] == "Bon.jpg"
    ci = manager.cis[ci_id]
    assert ci.invoice_file == "Bon.jpg"
    assert ci.manual_file == "m.pdf"
    assert (docs_dir(hass, "invoice") / ci_id / "Bon.jpg").read_bytes() == b"bon"

    resp = await client.get(f"/api/homecmdb/invoice/{ci_id}/Bon.jpg")
    assert resp.status == 200
    assert resp.headers["Content-Type"] == "image/jpeg"
    resp = await client.get(f"/api/homecmdb/invoice/{ci_id}/m.pdf")
    assert resp.status == 404

    # Setting a file name by hand is refused; clearing removes only the invoice.
    with pytest.raises(ValueError):
        manager.async_set_overrides(ci_id, {"invoice_file": "x.pdf"})
    manager.async_set_overrides(ci_id, {"invoice_file": None})
    await hass.async_block_till_done()
    assert manager.cis[ci_id].invoice_file is None
    assert manager.cis[ci_id].manual_file == "m.pdf"
    assert not (docs_dir(hass, "invoice") / ci_id).exists()
    assert (manuals_dir(hass) / ci_id / "m.pdf").exists()


def test_safe_name() -> None:
    """Only plain names with an allowed extension pass."""
    assert safe_name("a/b/c.JPG") == "c.jpg"
    assert safe_name("x.html") is None
    assert safe_name("noext") is None
