"""Summary sensors for HomeCMDB."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HomeCMDBConfigEntry
from .const import DOMAIN
from .inventory import SIGNAL_INVENTORY_UPDATED
from .problems import SIGNAL_PROBLEMS_UPDATED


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
            if ci.present_in_ha or ci.present_in_network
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

    @property
    def native_value(self) -> int:
        """Return the number of open problems."""
        return self._manager.problems.open_count

    async def async_added_to_hass(self) -> None:
        """Update when the problems change."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_PROBLEMS_UPDATED, self.async_write_ha_state
            )
        )
