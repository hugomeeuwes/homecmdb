"""Tests for the sidebar panel and its live-update subscription."""

from homeassistant.components import frontend
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.panel import FRONTEND_DIR, PANEL_ELEMENT


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_panel_registered_and_removed(hass: HomeAssistant) -> None:
    """The integration adds its own sidebar panel and removes it on unload."""
    assert (FRONTEND_DIR / f"{PANEL_ELEMENT}.js").is_file()
    entry = await _setup(hass)

    panel = hass.data[frontend.DATA_PANELS][DOMAIN]
    assert panel.sidebar_title == "HomeCMDB"
    assert panel.require_admin
    custom = panel.config["_panel_custom"]
    assert custom["name"] == PANEL_ELEMENT
    assert custom["module_url"].startswith(f"/{DOMAIN}_static/{PANEL_ELEMENT}.js?v=")

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert DOMAIN not in hass.data[frontend.DATA_PANELS]

    # Setting up again (e.g. after changing options) must not fail.
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert DOMAIN in hass.data[frontend.DATA_PANELS]


async def test_subscribe_sends_event_on_change(
    hass: HomeAssistant, hass_ws_client
) -> None:
    """The panel is told when the inventory changes."""
    await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "homecmdb/subscribe"})
    msg = await client.receive_json()
    assert msg["success"]
    sub_id = msg["id"]

    other = MockConfigEntry(domain="hue")
    other.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("hue", "lamp")}, name="Lamp"
    )
    # Registry changes are debounced in the inventory manager.
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data._debouncer.async_call()
    msg = await client.receive_json()
    assert msg["id"] == sub_id
    assert msg["type"] == "event"
