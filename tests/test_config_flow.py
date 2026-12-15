"""Tests for the config and options flow."""

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homecmdb.const import CONF_EXCLUDED_INTEGRATIONS, DOMAIN


async def test_user_flow(hass: HomeAssistant) -> None:
    """Setup needs only a confirmation and allows a single instance."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_flow(hass: HomeAssistant) -> None:
    """Excluded integrations can be chosen."""
    MockConfigEntry(domain="tuya").add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "sources"}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_EXCLUDED_INTEGRATIONS: ["tuya"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_EXCLUDED_INTEGRATIONS] == ["tuya"]


async def test_options_rules(hass) -> None:
    """The rules step stores disabled rules, grace periods and history."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain="homecmdb")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "rules"}
    )
    assert flow["step_id"] == "rules"
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "rules_enabled": ["offline", "ip_conflict"],
            "offline_grace": "30",
            "conflict_grace": "20",
            "history_days": "30",
        },
    )
    assert result["type"] == "create_entry"
    assert "new_device" in entry.options["rules_disabled"]
    assert "offline" not in entry.options["rules_disabled"]
    assert entry.options["offline_grace"] == 30
    assert entry.options["history_days"] == 30
