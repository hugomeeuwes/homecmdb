"""Map icons per CI and class; newest firmware at the manufacturer."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.models import ConfigurationItem
from custom_components.homecmdb.outdated import OutdatedChecker
from custom_components.homecmdb.vendor_firmware import (
    TplinkFirmwareSource,
    hardware_major,
    is_newer,
    source_for,
)

# Shape of a tp-link.com download page (titles as the site lists them).
TPLINK_PAGE = """
<html><body>
<div>Please choose hardware version: <a href="/en/support/download/tl-sg108e/v6/">V6</a></div>
<table><tr><th class="download-resource-name">
  TL-SG108E(UN)_V6.40_1.0.0 Build 20250710</th></tr>
<tr><td>Published Date: 2026-09-09</td></tr>
<tr><td>For TL-SG108E v6.0, v6.6, v6.40 and v6.46.</td></tr></table>
<table><tr><th>TL-SG108E(UN)_V6_1.0.0 Build 20230218</th></tr></table>
<table><tr><th>TL-SG108E(UN)_V5_1.0.0 Build 20240101</th></tr></table>
<table><tr><th>TL-SG105E(UN)_V6_9.9.9 Build 20990101</th></tr></table>
<p>Easy Smart Configuration Utility_V1.3.20.0</p>
</body></html>
"""
URL = "https://www.tp-link.com/en/support/download/tl-sg108e/v6/"


def _switch(**kw) -> ConfigurationItem:
    values = {
        "ci_id": "sw",
        "name": "TL-SG108E",
        "ci_class": "network_device",
        "first_seen": "x",
        "manufacturer": "TP-Link",
        "model": "TL-SG108E",
        "hardware_version": "TL-SG108E 6.0",
        "firmware": "1.0.0 Build 20230218 Rel.40771",
    }
    values.update(kw)
    return ConfigurationItem(**values)


def test_versions() -> None:
    """Version numbers first, then the build date; unreadable = not newer."""
    assert is_newer("1.0.0 Build 20250710", "1.0.0 Build 20230218 Rel.40771")
    assert not is_newer("1.0.0 Build 20230218", "1.0.0 Build 20230218 Rel.40771")
    assert is_newer("1.0.1", "1.0.0 Build 20990101")
    assert not is_newer("1.0.0", "1.0.0 Build 20230218")
    assert not is_newer("unknown", "1.0.0")
    assert hardware_major("TL-SG108E 6.0") == "6"
    assert hardware_major("V3") == "3"
    assert hardware_major("6.40") == "6"
    assert hardware_major(None) is None


def test_tplink_page() -> None:
    """Only the same model and hardware version count."""
    source = TplinkFirmwareSource()
    found = source_for(_switch())
    assert found is not None and found[1] == "tl-sg108e|6"
    assert source.page_url("tl-sg108e|6") == URL
    latest = source.latest("tl-sg108e|6", TPLINK_PAGE)
    assert latest is not None and latest.version == "1.0.0 Build 20250710"
    assert source.latest("tl-sg108e|5", TPLINK_PAGE).version.endswith("20240101")
    # Not TP-Link, no hardware version, or no firmware: no lookup.
    assert source_for(_switch(manufacturer="Netgear")) is None
    assert source_for(_switch(hardware_version=None)) is None
    assert source_for(_switch(firmware=None)) is None
    assert source_for(_switch(model="../etc")) is None


async def test_firmware_check(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch
) -> None:
    """A newer release becomes a pending update with a link to the page."""
    monkeypatch.setattr("custom_components.homecmdb.outdated.FIRMWARE_PAUSE", 0)

    class Inv:
        cis: dict | None = None

        def async_connection_updated(self):
            pass

    inv = Inv()
    old = _switch()
    current = _switch(ci_id="sw2", firmware="1.0.0 Build 20250710 Rel.1")
    other = _switch(ci_id="sw3", model="TL-SG116E", name="16")
    inv.cis = {c.ci_id: c for c in (old, current, other)}
    aioclient_mock.get(URL, text=TPLINK_PAGE)
    aioclient_mock.get(
        "https://www.tp-link.com/en/support/download/tl-sg116e/v6/", status=404
    )
    checker = OutdatedChecker(hass, inv, images=False, eol=False, firmware=True)
    checker._unsubs = []
    await checker.async_check()
    checker.async_apply(inv.cis)
    assert old.pending_updates == [
        {
            "source": "vendor_firmware",
            "title": "TP-Link TL-SG108E firmware",
            "installed": "1.0.0 Build 20230218 Rel.40771",
            "latest": "1.0.0 Build 20250710",
            "link": URL,
        }
    ]
    assert current.pending_updates == []
    assert other.pending_updates == []
    assert checker.firmware["tplink:tl-sg116e|6"]["error"] == "http_404"
    # The same page is read once for two switches of one model.
    assert sum(1 for c in aioclient_mock.mock_calls if str(c[1]) == URL) == 1


async def test_icons(hass: HomeAssistant, hass_ws_client) -> None:
    """Own icon per CI and per class, with checks on what is allowed."""
    src = MockConfigEntry(domain="shelly")
    src.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=src.entry_id, identifiers={("shelly", "p")}, name="Plug"
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = entry.runtime_data
    ci_id = next(c.ci_id for c in manager.cis.values() if c.ha_device_id == device.id)
    client = await hass_ws_client(hass)

    async def send(msg):
        await client.send_json_auto_id(msg)
        return await client.receive_json()

    ok = await send(
        {
            "type": "homecmdb/set_overrides",
            "ci_id": ci_id,
            "values": {"icon": "mdi:power-socket-eu"},
        }
    )
    assert ok["success"]
    assert manager.cis[ci_id].icon == "mdi:power-socket-eu"
    png = "data:image/png;base64,iVBORw0KGgo="
    assert (
        await send(
            {"type": "homecmdb/set_overrides", "ci_id": ci_id, "values": {"icon": png}}
        )
    )["success"]
    for bad in ("javascript:alert(1)", "/local/../secrets.yaml", "data:text/html,x"):
        result = await send(
            {"type": "homecmdb/set_overrides", "ci_id": ci_id, "values": {"icon": bad}}
        )
        assert not result["success"], bad

    cls = manager.cis[ci_id].ci_class
    assert (
        await send(
            {"type": "homecmdb/set_class_icon", "ci_class": cls, "icon": "mdi:lamp"}
        )
    )["success"]
    inv = await send({"type": "homecmdb/inventory"})
    assert inv["result"]["class_icons"] == {cls: "mdi:lamp"}
    assert not (
        await send(
            {"type": "homecmdb/set_class_icon", "ci_class": "nope", "icon": "mdi:x"}
        )
    )["success"]
    assert (
        await send({"type": "homecmdb/set_class_icon", "ci_class": cls, "icon": None})
    )["success"]
    assert manager.class_icons == {}
