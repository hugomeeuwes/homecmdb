"""Config and options flow for HomeCMDB."""

from __future__ import annotations

import uuid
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

from .adapters import ADAPTERS, CONNECTION_ADAPTERS, AdapterAuthError, AdapterError
from .connections import create_connection_adapter
from .const import (
    ADAPTER_NONE,
    BACKUP_DAY_CHOICES,
    BACKUP_KEEP_CHOICES,
    BATTERY_THRESHOLD_CHOICES,
    CERT_DAY_CHOICES,
    CONF_ADAPTER,
    CONF_API_ENABLED,
    CONF_BACKUP_DAYS,
    CONF_BACKUP_DOCUMENTS,
    CONF_BACKUP_KEEP,
    CONF_BATTERY_THRESHOLD,
    CONF_CERT_DAYS,
    CONF_CERTS_ENABLED,
    CONF_CHANGE_DAYS,
    CONF_CHECK_INTERVAL,
    CONF_CONFLICT_GRACE,
    CONF_CONNECTIONS,
    CONF_CVE_ENABLED,
    CONF_DISCOVERY_INTERVAL,
    CONF_ENERGY_ENABLED,
    CONF_EOL_ENABLED,
    CONF_EXCLUDED_INTEGRATIONS,
    CONF_FIRMWARE_LOOKUP_ENABLED,
    CONF_FOLLOW_RANDOM_MAC,
    CONF_HISTORY_DAYS,
    CONF_IMAGE_UPDATES_ENABLED,
    CONF_IPAM_ENABLED,
    CONF_IPAM_SUBNETS,
    CONF_MESH_ENABLED,
    CONF_NVD_API_KEY,
    CONF_OFFLINE_GRACE,
    CONF_PORT_SCAN_ENABLED,
    CONF_PROBLEM_EVENTS,
    CONF_PROBLEMS_ENABLED,
    CONF_REPORT_DAY,
    CONF_REPORT_ENABLED,
    CONF_REPORT_HOUR,
    CONF_REPORT_NOTIFY,
    CONF_ROUTER,
    CONF_RULES_DISABLED,
    CONF_SLEEPY_GRACE,
    CONF_STALE_ACTION,
    CONF_STALE_DAYS,
    CONF_TRANSIENT_DAYS,
    CONF_WARRANTY_DAYS,
    CONF_WIFI_ENABLED,
    DEFAULT_BACKUP_DAYS,
    DEFAULT_BACKUP_KEEP,
    DEFAULT_BATTERY_THRESHOLD,
    DEFAULT_CERT_DAYS,
    DEFAULT_CHANGE_DAYS,
    DEFAULT_CONFLICT_GRACE,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_OFFLINE_GRACE,
    DEFAULT_REPORT_DAY,
    DEFAULT_REPORT_HOUR,
    DEFAULT_SLEEPY_GRACE,
    DEFAULT_WARRANTY_DAYS,
    DOMAIN,
    GRACE_CHOICES,
    HISTORY_DAY_CHOICES,
    INTERVAL_CHOICES,
    STALE_DAY_CHOICES,
    STALE_HIDE,
    STALE_REMOVE,
    TRANSIENT_DAY_CHOICES,
    WARRANTY_DAY_CHOICES,
    scan_interval,
    stale_days,
    transient_days,
)
from .ipam import parse_subnets
from .problems import RULES
from .router import create_adapter
from .storage_info import async_storage_sizes, format_sizes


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
        self._connection_type: str | None = None
        self._router_config: dict[str, Any] | None = None
        self._router_report: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "sources",
                "router",
                "connections",
                "schedule",
                "cleanup",
                "rules",
                "modules",
                "backup_report",
            ],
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
                    CONF_TRANSIENT_DAYS: int(user_input[CONF_TRANSIENT_DAYS]),
                    CONF_FOLLOW_RANDOM_MAC: bool(user_input[CONF_FOLLOW_RANDOM_MAC]),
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
                    vol.Required(
                        CONF_TRANSIENT_DAYS, default=str(transient_days(options))
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[str(d) for d in TRANSIENT_DAY_CHOICES],
                            translation_key=CONF_TRANSIENT_DAYS,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        CONF_FOLLOW_RANDOM_MAC,
                        default=options.get(CONF_FOLLOW_RANDOM_MAC, True),
                    ): bool,
                }
            ),
        )

    async def async_step_rules(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Which problem rules run, their grace periods and the history."""
        if user_input is not None:
            enabled = set(user_input.get("rules_enabled") or [])
            return self._save(
                **{
                    CONF_RULES_DISABLED: [r for r in RULES if r not in enabled],
                    CONF_OFFLINE_GRACE: int(user_input[CONF_OFFLINE_GRACE]),
                    CONF_SLEEPY_GRACE: int(
                        user_input.get(CONF_SLEEPY_GRACE, DEFAULT_SLEEPY_GRACE)
                    ),
                    CONF_CONFLICT_GRACE: int(user_input[CONF_CONFLICT_GRACE]),
                    CONF_BATTERY_THRESHOLD: int(user_input[CONF_BATTERY_THRESHOLD]),
                    CONF_WARRANTY_DAYS: int(user_input[CONF_WARRANTY_DAYS]),
                    CONF_CERT_DAYS: int(
                        user_input.get(CONF_CERT_DAYS, DEFAULT_CERT_DAYS)
                    ),
                    CONF_HISTORY_DAYS: int(user_input[CONF_HISTORY_DAYS]),
                }
            )
        options = self.config_entry.options
        disabled = set(options.get(CONF_RULES_DISABLED) or [])

        def choice(values: tuple[int, ...], key: str) -> SelectSelector:
            return SelectSelector(
                SelectSelectorConfig(
                    options=[str(v) for v in values],
                    translation_key=key,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )

        return self.async_show_form(
            step_id="rules",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        "rules_enabled", default=[r for r in RULES if r not in disabled]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=list(RULES),
                            multiple=True,
                            translation_key="rules",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Required(
                        CONF_OFFLINE_GRACE,
                        default=str(
                            options.get(CONF_OFFLINE_GRACE, DEFAULT_OFFLINE_GRACE)
                        ),
                    ): choice(GRACE_CHOICES, "grace"),
                    vol.Required(
                        CONF_SLEEPY_GRACE,
                        default=str(
                            options.get(CONF_SLEEPY_GRACE, DEFAULT_SLEEPY_GRACE)
                        ),
                    ): choice(GRACE_CHOICES, "grace"),
                    vol.Required(
                        CONF_CONFLICT_GRACE,
                        default=str(
                            options.get(CONF_CONFLICT_GRACE, DEFAULT_CONFLICT_GRACE)
                        ),
                    ): choice(GRACE_CHOICES, "grace"),
                    vol.Required(
                        CONF_BATTERY_THRESHOLD,
                        default=str(
                            options.get(
                                CONF_BATTERY_THRESHOLD, DEFAULT_BATTERY_THRESHOLD
                            )
                        ),
                    ): choice(BATTERY_THRESHOLD_CHOICES, "battery_threshold"),
                    vol.Required(
                        CONF_WARRANTY_DAYS,
                        default=str(
                            options.get(CONF_WARRANTY_DAYS, DEFAULT_WARRANTY_DAYS)
                        ),
                    ): choice(WARRANTY_DAY_CHOICES, "warranty_days"),
                    vol.Required(
                        CONF_CERT_DAYS,
                        default=str(options.get(CONF_CERT_DAYS, DEFAULT_CERT_DAYS)),
                    ): choice(CERT_DAY_CHOICES, "cert_days"),
                    vol.Required(
                        CONF_HISTORY_DAYS,
                        default=str(
                            options.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS)
                        ),
                    ): choice(HISTORY_DAY_CHOICES, "history_days"),
                }
            ),
        )

    async def async_step_modules(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Switch modules on or off, with their disk and log impact."""
        if user_input is not None:
            return self._save(
                **{
                    **{key: bool(user_input.get(key)) for key in _MODULE_TOGGLES},
                    CONF_CVE_ENABLED: bool(user_input.get(CONF_CVE_ENABLED)),
                    **{key: bool(user_input.get(key)) for key in _OPT_IN_TOGGLES},
                    CONF_NVD_API_KEY: (user_input.get(CONF_NVD_API_KEY) or "").strip(),
                    CONF_IPAM_SUBNETS: ", ".join(
                        str(n) for n in parse_subnets(user_input.get(CONF_IPAM_SUBNETS))
                    ),
                    CONF_CHANGE_DAYS: int(
                        user_input.get(CONF_CHANGE_DAYS, DEFAULT_CHANGE_DAYS)
                    ),
                }
            )
        options = self.config_entry.options
        sizes = await async_storage_sizes(self.hass)
        return self.async_show_form(
            step_id="modules",
            description_placeholders={"storage": format_sizes(sizes)},
            data_schema=vol.Schema(
                {
                    **{
                        vol.Required(key, default=options.get(key, True)): bool
                        for key in _MODULE_TOGGLES
                    },
                    vol.Required(
                        CONF_CVE_ENABLED, default=options.get(CONF_CVE_ENABLED, False)
                    ): bool,
                    **{
                        vol.Required(key, default=options.get(key, False)): bool
                        for key in _OPT_IN_TOGGLES
                    },
                    vol.Required(
                        CONF_CHANGE_DAYS,
                        default=str(options.get(CONF_CHANGE_DAYS, DEFAULT_CHANGE_DAYS)),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[str(v) for v in HISTORY_DAY_CHOICES],
                            translation_key="history_days",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Optional(
                        CONF_IPAM_SUBNETS,
                        description={
                            "suggested_value": options.get(CONF_IPAM_SUBNETS, "")
                        },
                    ): str,
                    vol.Optional(
                        CONF_NVD_API_KEY,
                        description={
                            "suggested_value": options.get(CONF_NVD_API_KEY, "")
                        },
                    ): str,
                }
            ),
        )

    async def async_step_backup_report(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Back-up schedule and the weekly report."""
        ints = (
            CONF_BACKUP_DAYS,
            CONF_BACKUP_KEEP,
            CONF_REPORT_DAY,
            CONF_REPORT_HOUR,
        )
        bools = (CONF_BACKUP_DOCUMENTS, CONF_REPORT_ENABLED, CONF_REPORT_NOTIFY)
        if user_input is not None:
            return self._save(
                **{key: int(user_input[key]) for key in ints},
                **{key: bool(user_input.get(key)) for key in bools},
            )
        options = self.config_entry.options

        def choice(values: Any, key: str, default: int) -> Any:
            config = SelectSelectorConfig(
                options=[str(v) for v in values], mode=SelectSelectorMode.DROPDOWN
            )
            if key != CONF_REPORT_HOUR:  # hours need no translation
                config["translation_key"] = key
            return vol.Required(key, default=str(options.get(key, default))), (
                SelectSelector(config)
            )

        fields = dict(
            [
                choice(BACKUP_DAY_CHOICES, CONF_BACKUP_DAYS, DEFAULT_BACKUP_DAYS),
                choice(BACKUP_KEEP_CHOICES, CONF_BACKUP_KEEP, DEFAULT_BACKUP_KEEP),
            ]
        )
        fields[
            vol.Required(
                CONF_BACKUP_DOCUMENTS,
                default=options.get(CONF_BACKUP_DOCUMENTS, True),
            )
        ] = bool
        fields[
            vol.Required(
                CONF_REPORT_ENABLED, default=options.get(CONF_REPORT_ENABLED, True)
            )
        ] = bool
        fields.update(
            [
                choice(range(7), CONF_REPORT_DAY, DEFAULT_REPORT_DAY),
                choice(range(24), CONF_REPORT_HOUR, DEFAULT_REPORT_HOUR),
            ]
        )
        fields[
            vol.Required(
                CONF_REPORT_NOTIFY, default=options.get(CONF_REPORT_NOTIFY, True)
            )
        ] = bool
        return self.async_show_form(
            step_id="backup_report", data_schema=vol.Schema(fields)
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
            adapter = create_adapter(self.hass, config)
            try:
                await adapter.async_get_router_info()
                checks = await adapter.async_check_privileges()
                excess = await adapter.async_excess_privileges()
            except AdapterAuthError:
                errors["base"] = "invalid_auth"
            except AdapterError:
                errors["base"] = "cannot_connect"
            else:
                self._router_config = config
                self._router_report = _privilege_report(checks, excess)
                # Always show the result, also when all is well, so the
                # user can see which (optional) privileges work.
                return await self.async_step_router_check()
            defaults = user_input

        # OPNsense uses the original step; other routers have their own step
        # (and so their own instructions in the translations).
        step_id = (
            "router_settings"
            if self._adapter_type == "opnsense"
            else f"router_{self._adapter_type}"
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=adapter_cls.options_schema(defaults),
            description_placeholders={"adapter": adapter_cls.name},
            errors=errors,
        )

    async_step_router_openwrt = async_step_router_settings
    async_step_router_pfsense = async_step_router_settings

    async def async_step_router_check(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Result of the privilege test; save anyway or go back."""
        assert self._router_config is not None
        if user_input is not None:
            if user_input.get("save_anyway"):
                return self._save(**{CONF_ROUTER: self._router_config})
            return await self.async_step_router_settings()
        report = self._router_report
        return self.async_show_form(
            step_id="router_check",
            data_schema=vol.Schema(
                {vol.Required("save_anyway", default=report["ok"]): bool}
            ),
            description_placeholders={
                "checks": report["text"],
                "excess": report["excess"],
            },
        )

    # --- Connections (devices HomeCMDB may log in on) ----------------------

    def _connections(self) -> list[dict[str, Any]]:
        return list(self.config_entry.options.get(CONF_CONNECTIONS) or [])

    def _suggestions(self) -> list[dict[str, Any]]:
        """Open connection suggestions with names and addresses."""
        manager = getattr(self.config_entry, "runtime_data", None)
        problems = getattr(manager, "problems", None)
        if problems is None:
            return []
        out: list[dict[str, Any]] = []
        for problem in problems.problems.values():
            if problem.rule != "connect_suggestion" or problem.status != "open":
                continue
            if problem.details.get("target") == "ha_integration":
                continue  # set up in Home Assistant, shown in the panel
            cis = [manager.cis[c] for c in problem.ci_ids if c in manager.cis]
            out.append(
                {
                    **problem.details,
                    "names": [c.name for c in cis],
                    "ips": [ip for c in cis for ip in c.ip_addresses[:1]],
                }
            )
        return sorted(out, key=lambda s: (s["how"], s["target"]))

    async def async_step_connections(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Overview of connections and suggestions; add or remove."""
        current = [
            f"- {CONNECTION_ADAPTERS[c['adapter']].name}: {c.get('url', '')}"
            for c in self._connections()
            if c.get("adapter") in CONNECTION_ADAPTERS
        ]
        suggested = [
            f"- {', '.join(s['names'][:3])}"
            + (f" ({', '.join(s['ips'][:3])})" if s["ips"] else "")
            + f": {_how_text(s)}"
            for s in self._suggestions()
        ]
        options = ["connection_add"]
        if current:
            options.append("connection_remove")
        return self.async_show_menu(
            step_id="connections",
            menu_options=options,
            description_placeholders={
                "current": "\n".join(current) or "-",
                "suggestions": "\n".join(suggested) or "-",
            },
        )

    async def async_step_connection_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the kind of device."""
        if user_input is not None:
            self._connection_type = user_input[CONF_ADAPTER]
            return await self.async_step_connection_settings()
        return self.async_show_form(
            step_id="connection_add",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADAPTER): SelectSelector(
                        SelectSelectorConfig(
                            options=list(CONNECTION_ADAPTERS),
                            translation_key="connection_adapter",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_connection_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Login of the device; tested (read once) before saving."""
        assert self._connection_type is not None
        adapter_cls = CONNECTION_ADAPTERS[self._connection_type]
        errors: dict[str, str] = {}
        detail = ""
        defaults: dict[str, Any] = {}
        # Pre-fill the address of a suggested device of this kind.
        taken = {c.get("url") for c in self._connections()}
        for sug in self._suggestions():
            if sug.get("adapter") == self._connection_type:
                ip = next((i for i in sug["ips"] if i not in taken), None)
                if ip:
                    defaults["url"] = ip
                    break
        if user_input is not None:
            config = {
                "id": uuid.uuid4().hex[:8],
                CONF_ADAPTER: self._connection_type,
                **user_input,
            }
            try:
                await create_connection_adapter(self.hass, config).async_get_data()
            except AdapterAuthError as err:
                detail = str(err)
                # Switches tell why (busy, blocked, reset, ...).
                code = getattr(err, "code", None)
                errors["base"] = (
                    f"switch_{code}"
                    if code and code != "rejected"
                    else "invalid_auth_device"
                )
            except AdapterError as err:
                detail = str(err)
                errors["base"] = "cannot_connect_device"
            else:
                return self._save(**{CONF_CONNECTIONS: [*self._connections(), config]})
            defaults = user_input
        return self.async_show_form(
            step_id=f"connection_{self._connection_type}",
            data_schema=adapter_cls.options_schema(defaults),
            errors=errors,
            description_placeholders={"error": detail},
        )

    async def async_step_connection_proxmox(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Proxmox VE login form (own step for its help text)."""
        self._connection_type = "proxmox"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_pihole(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pi-hole login form."""
        self._connection_type = "pihole"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_adguard(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """AdGuard Home login form."""
        self._connection_type = "adguard"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_technitium(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Technitium DNS Server token form."""
        self._connection_type = "technitium"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_tplink_easy_smart(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """TP-Link Easy Smart switch login form."""
        self._connection_type = "tplink_easy_smart"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_snmp_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Managed switch over SNMP."""
        self._connection_type = "snmp_switch"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_docker(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Docker host through a read-only API proxy."""
        self._connection_type = "docker"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_portainer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Portainer access token."""
        self._connection_type = "portainer"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_snmp_printer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Network printer over SNMP."""
        self._connection_type = "snmp_printer"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_omv(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """openmediavault admin login."""
        self._connection_type = "omv"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_synology(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Synology DSM login."""
        self._connection_type = "synology"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_truenas(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """TrueNAS API key."""
        self._connection_type = "truenas"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_unraid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Unraid API key."""
        self._connection_type = "unraid"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_qnap(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """QNAP login."""
        self._connection_type = "qnap"
        return await self.async_step_connection_settings(user_input)

    async def async_step_connection_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove connections."""
        connections = self._connections()
        if user_input is not None:
            drop = set(user_input.get(CONF_CONNECTIONS) or [])
            return self._save(
                **{
                    CONF_CONNECTIONS: [
                        c for c in connections if c.get("id") not in drop
                    ]
                }
            )
        return self.async_show_form(
            step_id="connection_remove",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_CONNECTIONS, default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                {
                                    "value": c["id"],
                                    "label": f"{CONNECTION_ADAPTERS[c['adapter']].name}"
                                    f" {c.get('url', '')}"
                                    if c.get("adapter") in CONNECTION_ADAPTERS
                                    else c["id"],
                                }
                                for c in connections
                                if c.get("id")
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )


# Modules that are on by default and can be switched off.
_MODULE_TOGGLES = (
    CONF_WIFI_ENABLED,
    CONF_MESH_ENABLED,
    CONF_ENERGY_ENABLED,
    CONF_PROBLEMS_ENABLED,
    CONF_PROBLEM_EVENTS,
    CONF_IPAM_ENABLED,
    CONF_CERTS_ENABLED,
    CONF_API_ENABLED,
)
# Off by default: they look things up online or probe devices.
_OPT_IN_TOGGLES = (
    CONF_IMAGE_UPDATES_ENABLED,
    CONF_EOL_ENABLED,
    CONF_FIRMWARE_LOOKUP_ENABLED,
    CONF_PORT_SCAN_ENABLED,
)


def _how_text(suggestion: dict[str, Any]) -> str:
    """Short, language-neutral hint of what to set up."""
    if suggestion.get("how") == "connection":
        return CONNECTION_ADAPTERS[suggestion["adapter"]].name
    if suggestion.get("how") == "router":
        return f"Router: {ADAPTERS[suggestion['adapter']].name}"
    if suggestion.get("integration"):
        return f"Home Assistant: {suggestion['integration']}"
    return suggestion.get("target", "")


def _privilege_report(
    checks: dict[str, bool | None], excess: list[str]
) -> dict[str, Any]:
    """Text per privilege (✅ works, ❌ missing, ➖ not installed) and verdict.

    A DHCP server that is not installed is fine; at least the dashboard,
    the ARP table and one DHCP server that is installed must be readable.
    Privileges marked "optional" never block saving.
    """
    optional = {k for k in checks if "optional" in k.lower()}
    dhcp = {k: v for k, v in checks.items() if "DHCP" in k and k not in optional}
    dhcp_used = any(dhcp.values())
    lines = []
    for label, ok in checks.items():
        if ok:
            mark = "✅"
        elif label in optional and ok is None:
            mark = "➖"  # optional and not installed
        elif label in dhcp and (dhcp_used or ok is None):
            mark = "➖"  # another DHCP server is readable / not installed
        else:
            mark = "❌"
        lines.append(f"{mark} {label}")
    core_ok = all(v for k, v in checks.items() if k not in dhcp and k not in optional)
    dhcp_ok = not dhcp or dhcp_used or all(v is None for v in dhcp.values())
    return {
        "ok": core_ok and dhcp_ok,
        "text": "\n".join(lines) or "-",
        "excess": ", ".join(excess) or "-",
    }
