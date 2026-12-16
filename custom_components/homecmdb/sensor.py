"""Summary sensors for HomeCMDB."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HomeCMDBConfigEntry
from .const import DOMAIN
from .inventory import SIGNAL_INVENTORY_UPDATED
from .problems import NOT_COUNTED_RULES, NOTICE_RULES, SIGNAL_PROBLEMS_UPDATED

MAX_CARD_PROBLEMS = 25
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeCMDBConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities(
        [ConfigurationItemCountSensor(entry), OpenProblemCountSensor(entry)]
    )


class _HomeCMDBSensor(SensorEntity):
    """Base for the summary sensors on the HomeCMDB service device."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_should_poll = False

    def __init__(self, entry: HomeCMDBConfigEntry) -> None:
        """Initialise the sensor."""
        self._manager = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="HomeCMDB",
            entry_type=DeviceEntryType.SERVICE,
        )


class ConfigurationItemCountSensor(_HomeCMDBSensor):
    """Number of configuration items in the inventory."""

    _attr_translation_key = "configuration_items"

    @property
    def native_value(self) -> int:
        """Return the number of CIs present in HA or seen by the router."""
        return sum(
            1
            for ci in self._manager.cis.values()
            if (ci.present_in_ha or ci.present_in_network) and not ci.stale
        )

    async def async_added_to_hass(self) -> None:
        """Update when the inventory changes."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_INVENTORY_UPDATED, self.async_write_ha_state
            )
        )


class OpenProblemCountSensor(_HomeCMDBSensor):
    """Number of open (not ignored) problems."""

    _attr_translation_key = "open_problems"
    # The list is for the dashboard card; keep it out of the database.
    _unrecorded_attributes = frozenset(
        {"problems", "by_rule", "by_severity", "new_devices"}
    )

    @property
    def native_value(self) -> int:
        """Return the number of open problems."""
        return self._manager.problems.open_count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Open problems for the dashboard card (most severe first)."""
        cis = self._manager.cis
        open_problems = [
            p
            for p in self._manager.problems.problems.values()
            if p.status == "open" and p.rule not in NOT_COUNTED_RULES
        ]
        # Most important first: priority, then severity, then newest.
        open_problems.sort(key=lambda p: p.since, reverse=True)
        open_problems.sort(
            key=lambda p: (-p.priority, _SEVERITY_ORDER.get(p.severity, 9))
        )
        by_rule: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        for problem in open_problems:
            by_rule[problem.rule] = by_rule.get(problem.rule, 0) + 1
            by_severity[problem.severity] = by_severity.get(problem.severity, 0) + 1
        new_devices = sum(
            1
            for p in self._manager.problems.problems.values()
            if p.status == "open" and p.rule in NOTICE_RULES
        )
        return {
            "new_devices": new_devices,
            "by_rule": by_rule,
            "by_severity": by_severity,
            "problems": [
                {
                    "rule": p.rule,
                    "severity": p.severity,
                    "priority": p.priority,
                    "since": p.since,
                    "ci_ids": p.ci_ids,
                    "names": [cis[c].name for c in p.ci_ids if c in cis],
                    **{
                        k: p.details[k]
                        for k in (
                            "title",
                            "installed_version",
                            "latest_version",
                            "ip",
                            "count",
                        )
                        if k in p.details
                    },
                }
                for p in open_problems[:MAX_CARD_PROBLEMS]
            ],
        }

    async def async_added_to_hass(self) -> None:
        """Update when the problems change."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_PROBLEMS_UPDATED, self.async_write_ha_state
            )
        )
