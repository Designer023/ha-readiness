"""Readiness binary sensors: target met, outage mode, per-kit ready."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import KitEntityMixin, ReadinessEntity, track_kits


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TargetMetSensor(coordinator), OutageSensor(coordinator)])
    track_kits(coordinator, entry, async_add_entities, lambda c, kit_id: [KitReadySensor(c, kit_id)])


class TargetMetSensor(ReadinessEntity, BinarySensorEntity):
    _attr_name = "Target met"
    _attr_icon = "mdi:shield-check"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "target_met")

    @property
    def is_on(self) -> bool:
        return self.result["target_met"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"weakest": self.result["weakest"], "target_days": self.result["target_days"]}


class OutageSensor(ReadinessEntity, BinarySensorEntity):
    _attr_name = "Outage mode"
    _attr_icon = "mdi:power-plug-off"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "outage_mode")

    @property
    def is_on(self) -> bool:
        return self.result["outage"]["active"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {k: v for k, v in self.result["outage"].items() if k != "active"}


class KitReadySensor(KitEntityMixin, ReadinessEntity, BinarySensorEntity):
    def __init__(self, coordinator, kit_id: str) -> None:
        super().__init__(coordinator, f"kit_{kit_id}")
        self._kit_id = kit_id
        self._attr_icon = (coordinator.kit(kit_id) or {}).get("icon") or "mdi:bag-checked"

    @property
    def name(self) -> str:
        return f"{(self.kit or {}).get('name', 'Kit')} packed"

    @property
    def is_on(self) -> bool | None:
        kr = self.kit_result
        return kr["ready_pct"] == 100 if kr else None
