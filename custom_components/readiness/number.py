"""Readiness number: the N-day outage target."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import ReadinessEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([TargetDaysNumber(hass.data[DOMAIN][entry.entry_id])])


class TargetDaysNumber(ReadinessEntity, NumberEntity):
    _attr_name = "Target days"
    _attr_icon = "mdi:calendar-range"
    _attr_native_min_value = 1
    _attr_native_max_value = 90
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "target_days")

    @property
    def native_value(self) -> int:
        return self.result["target_days"]

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_apply("household.update", {"target_days": int(value)})
