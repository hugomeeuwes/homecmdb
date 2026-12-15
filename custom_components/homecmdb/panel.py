"""Sidebar panel for HomeCMDB, registered by the integration itself."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

PANEL_URL_PATH = DOMAIN
PANEL_ELEMENT = "homecmdb-panel"
STATIC_URL = f"/{DOMAIN}_static"
DATA_STATIC_REGISTERED = f"{DOMAIN}_static_registered"
FRONTEND_DIR = Path(__file__).parent / "frontend"


async def async_register_panel(hass: HomeAssistant) -> None:
    """Serve the panel code and add the panel to the sidebar."""
    if not hass.data.get(DATA_STATIC_REGISTERED):
        # Static paths cannot be removed again, so register them only once.
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), cache_headers=False)]
        )
        hass.data[DATA_STATIC_REGISTERED] = True

    if PANEL_URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        return
    integration = await async_get_integration(hass, DOMAIN)
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name=PANEL_ELEMENT,
        frontend_url_path=PANEL_URL_PATH,
        # The version in the URL makes browsers load new code after an update.
        module_url=f"{STATIC_URL}/{PANEL_ELEMENT}.js?v={integration.version}",
        sidebar_title="HomeCMDB",
        sidebar_icon="mdi:lan",
        require_admin=True,
        config={},
    )


def async_unregister_panel(hass: HomeAssistant) -> None:
    """Remove the panel from the sidebar."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH)
