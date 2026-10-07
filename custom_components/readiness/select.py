"""Readiness select: which guidance profile sets the targets."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .engine import list_profiles
from .entity import ReadinessEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([ProfileSelect(hass.data[DOMAIN][entry.entry_id])])


class ProfileSelect(ReadinessEntity, SelectEntity):
    _attr_name = "Guidance profile"
    _attr_icon = "mdi:earth"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "profile")
        self._profiles = list_profiles(coordinator.profiles)
        self._attr_options = [p["name"] for p in self._profiles]

    @property
    def current_option(self) -> str | None:
        current = self.result["profile"]
        return next((p["name"] for p in self._profiles if p["id"] == current), None)

    async def async_select_option(self, option: str) -> None:
        profile = next(p for p in self._profiles if p["name"] == option)
        await self.coordinator.async_apply("household.update", {"profile": profile["id"]})
