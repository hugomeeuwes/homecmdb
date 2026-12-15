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

from .adapters import ADAPTERS, AdapterAuthError, AdapterError
from .const import (
    ADAPTER_NONE,
    CONF_ADAPTER,
    CONF_CHECK_INTERVAL,
    CONF_CVE_ENABLED,
    CONF_DISCOVERY_INTERVAL,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_NVD_API_KEY,
    CONF_ROUTER,
    CONF_STALE_ACTION,
    CONF_STALE_DAYS,
    DOMAIN,
    INTERVAL_CHOICES,
    STALE_DAY_CHOICES,
    STALE_HIDE,
    STALE_REMOVE,
    scan_interval,
    stale_days,
)
from .router import create_adapter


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
    """Choose inventory sources and an optional router adapter."""

    def __init__(self) -> None:
        """Initialise the flow."""
        self._adapter_type: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["sources", "router", "schedule", "cleanup", "modules"],
        )

    def _save(self, **changes: Any) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def async_step_sources(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which integrations count towards the inventory."""
        if user_input is not None:
            return self._save(**user_input)

        domains = {
            entry.domain
            for entry in self.hass.config_entries.async_entries()
            if entry.domain != DOMAIN
        }
        current = self.config_entry.options.get(CONF_EXCLUDED_INTEGRATIONS, [])
        return self.async_show_form(
            step_id="sources",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_EXCLUDED_INTEGRATIONS, default=current
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=sorted(domains | set(current)),
                            multiple=True,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_schedule(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How often to discover and to run the problem rules (or manually)."""
        if user_input is not None:
            return self._save(**{k: int(v) for k, v in user_input.items()})

        options = self.config_entry.options
        selector = SelectSelector(
            SelectSelectorConfig(
                options=[str(s) for s in INTERVAL_CHOICES],
                translation_key="interval",
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
        return self.async_show_form(
            step_id="schedule",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        key, default=str(scan_interval(options, key))
                    ): selector
                    for key in (CONF_DISCOVERY_INTERVAL, CONF_CHECK_INTERVAL)
                }
            ),
        )

    async def async_step_cleanup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """When to hide or forget items that are gone."""
        if user_input is not None:
            return self._save(
                **{
                    CONF_STALE_DAYS: int(user_input[CONF_STALE_DAYS]),
                    CONF_STALE_ACTION: user_input[CONF_STALE_ACTION],
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="cleanup",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_STALE_DAYS, default=str(stale_days(options))
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[str(d) for d in STALE_DAY_CHOICES],
                            translation_key=CONF_STALE_DAYS,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        CONF_STALE_ACTION,
                        default=options.get(CONF_STALE_ACTION, STALE_HIDE),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[STALE_HIDE, STALE_REMOVE],
                            translation_key=CONF_STALE_ACTION,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )

    async def async_step_modules(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Optional modules that use the internet (off by default)."""
        if user_input is not None:
            return self._save(
                **{
                    CONF_CVE_ENABLED: bool(user_input.get(CONF_CVE_ENABLED)),
                    CONF_NVD_API_KEY: (user_input.get(CONF_NVD_API_KEY) or "").strip(),
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="modules",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CVE_ENABLED, default=options.get(CONF_CVE_ENABLED, False)
                    ): bool,
                    vol.Optional(
                        CONF_NVD_API_KEY,
                        description={
                            "suggested_value": options.get(CONF_NVD_API_KEY, "")
                        },
                    ): str,
                }
            ),
        )

    async def async_step_router(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a router adapter (or none)."""
        current = self.config_entry.options.get(CONF_ROUTER) or {}
        if user_input is not None:
            adapter_type = user_input[CONF_ADAPTER]
            if adapter_type == ADAPTER_NONE:
                return self._save(**{CONF_ROUTER: None})
            self._adapter_type = adapter_type
            return await self.async_step_router_settings()

        return self.async_show_form(
            step_id="router",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ADAPTER, default=current.get(CONF_ADAPTER, ADAPTER_NONE)
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[ADAPTER_NONE, *ADAPTERS],
                            translation_key=CONF_ADAPTER,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_router_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connection settings of the chosen adapter; tested before saving."""
        assert self._adapter_type is not None
        adapter_cls = ADAPTERS[self._adapter_type]
        current = self.config_entry.options.get(CONF_ROUTER) or {}
        defaults = current if current.get(CONF_ADAPTER) == self._adapter_type else {}
        errors: dict[str, str] = {}

        if user_input is not None:
            config = {CONF_ADAPTER: self._adapter_type, **user_input}
            try:
                await create_adapter(self.hass, config).async_get_router_info()
            except AdapterAuthError:
                errors["base"] = "invalid_auth"
            except AdapterError:
                errors["base"] = "cannot_connect"
            else:
                return self._save(**{CONF_ROUTER: config})
            defaults = user_input

        return self.async_show_form(
            step_id="router_settings",
            data_schema=adapter_cls.options_schema(defaults),
            description_placeholders={"adapter": adapter_cls.name},
            errors=errors,
        )
