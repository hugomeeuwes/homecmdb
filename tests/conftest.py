"""Fixtures for HomeCMDB tests."""

import pytest
from homeassistant.core import HomeAssistant


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Write back-ups and documents to a temporary folder, not to the repo."""
    return hass_tmp_config_dir


@pytest.fixture(autouse=True)
def mock_frontend(hass: HomeAssistant):
    """Pretend the frontend is loaded.

    The real frontend needs the large hass_frontend package, which the test
    environment does not install; panel registration itself still runs.
    """
    hass.config.components.update({"frontend", "panel_custom"})
    yield
