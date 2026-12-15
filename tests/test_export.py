"""Tests for manual devices and the Excel/CSV export."""

import base64
import io
import zipfile

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.export import build_sheets, to_csv, to_xlsx


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_manual_devices(hass: HomeAssistant, hass_ws_client) -> None:
    """Devices can be added and removed by hand, with or without IP/MAC."""
    entry = await _setup(hass)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id(
        {
            "type": f"{DOMAIN}/add_manual",
            "name": "Patchpaneel",
            "ci_class": "hardware",
            "ip": "192.168.1.50",
            "model": "24p",
        }
    )
    res = await client.receive_json()
    assert res["success"], res
    ci_id = res["result"]["ci_id"]
    ci = entry.runtime_data.cis[ci_id]
    assert ci.manual and ci.name == "Patchpaneel" and ci.model == "24p"
    assert ci.ip_addresses == ["192.168.1.50"]
    assert ci.sources["name"] == "manual"

    await client.send_json_auto_id(
        {
            "type": f"{DOMAIN}/add_manual",
            "name": "Printer",
            "ci_class": "hardware",
            "mac": "AA-BB-CC-DD-EE-FF",
        }
    )
    res = await client.receive_json()
    printer = entry.runtime_data.cis[res["result"]["ci_id"]]
    assert printer.interfaces[0].address == "aa:bb:cc:dd:ee:ff"
    assert printer.ci_class == "hardware" and printer.manual

    # Bad input is refused.
    for bad in ({"ip": "1.2.3"}, {"mac": "xx"}, {"mac": "aa:bb:cc:dd:ee:ff"}):
        await client.send_json_auto_id(
            {"type": f"{DOMAIN}/add_manual", "name": "X", "ci_class": "hardware", **bad}
        )
        assert not (await client.receive_json())["success"]

    # Survives a rebuild; HA devices cannot be removed this way.
    entry.runtime_data.async_rebuild()
    assert ci_id in entry.runtime_data.cis
    other = MockConfigEntry(domain="hue")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("hue", "1")}, name="Lamp"
    )
    entry.runtime_data.async_rebuild()
    ha_ci = next(
        c for c in entry.runtime_data.cis.values() if c.ha_device_id == device.id
    )
    await client.send_json_auto_id(
        {"type": f"{DOMAIN}/remove_manual", "ci_id": ha_ci.ci_id}
    )
    assert not (await client.receive_json())["success"]

    await client.send_json_auto_id({"type": f"{DOMAIN}/remove_manual", "ci_id": ci_id})
    assert (await client.receive_json())["success"]
    assert ci_id not in entry.runtime_data.cis


async def test_export(hass: HomeAssistant, hass_ws_client) -> None:
    """The workbook has four tabs and opens as a valid zip; CSV has the CIs."""
    entry = await _setup(hass)
    entry.runtime_data.async_add_manual("NAS & <co>", "hardware", ip="192.168.1.9")

    sheets = build_sheets(entry.runtime_data)
    assert [s[0] for s in sheets] == ["CIs", "Relationships", "Problems", "Exceptions"]
    data = to_xlsx(sheets)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        assert "NAS &amp; &lt;co&gt;" in sheet
        assert "xl/workbook.xml" in archive.namelist()
    assert "NAS & <co>" in to_csv(sheets[0][1], sheets[0][2])

    client = await hass_ws_client(hass)
    for fmt in ("xlsx", "csv"):
        await client.send_json_auto_id({"type": f"{DOMAIN}/export", "format": fmt})
        res = await client.receive_json()
        assert res["success"], res
        assert res["result"]["filename"].endswith(f".{fmt}")
        assert base64.b64decode(res["result"]["data"])
