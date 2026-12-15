"""Config and options flow for HomeCMDB."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_EXCLUDED_INTEGRATIONS, DOMAIN


class HomeCMDBConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the initial setup. No input needed: HA is the first source."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setup."""
        if user_input is not None:
            return self.async_create_entry(title="HomeCMDB", data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return HomeCMDBOptionsFlow()


class HomeCMDBOptionsFlow(OptionsFlow):
    """Choose which integrations count towards the inventory."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        domains = sorted(
            {
                entry.domain
                for entry in self.hass.config_entries.async_entries()
                if entry.domain != DOMAIN
            }
        )
        current = self.config_entry.options.get(CONF_EXCLUDED_INTEGRATIONS, [])
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_EXCLUDED_INTEGRATIONS, default=current
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=sorted(set(domains) | set(current)),
                            multiple=True,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )
