"""Fixtures for HomeCMDB tests."""

import pytest
from homeassistant.core import HomeAssistant


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom_components in every test."""
    yield


@pytest.fixture(autouse=True)
def mock_frontend(hass: HomeAssistant):
    """Pretend the frontend is loaded.

    The real frontend needs the large hass_frontend package, which the test
    environment does not install; panel registration itself still runs.
    """
    hass.config.components.update({"frontend", "panel_custom"})
    yield
