"""Readiness sensors: headline days covered, score, per-category coverage, counts and kits."""

from __future__ import annotations

from typing import Any, Callable

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DAY_CATEGORIES, DOMAIN, PERCENT_CATEGORIES
from .engine import CATEGORIES
from .entity import KitEntityMixin, ReadinessEntity, track_kits


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = [
        DaysCoveredSensor(coordinator),
        ScoreSensor(coordinator),
        CountSensor(coordinator, "expiring_soon", "Expiring soon", "mdi:calendar-alert", lambda r: r["expiring"]),
        CountSensor(coordinator, "expired", "Expired", "mdi:calendar-remove", lambda r: r["expired"]),
        CountSensor(coordinator, "tasks_due", "Tasks due", "mdi:clipboard-clock", lambda r: r["tasks_due"]),
        CountSensor(coordinator, "checks_due", "Checks due", "mdi:magnify-scan", lambda r: r["checks_due"]),
        CountSensor(coordinator, "shortfalls", "Shortfalls", "mdi:cart-alert", lambda r: r["shopping"]),
        CountSensor(coordinator, "to_sort", "To sort", "mdi:barcode-scan",
                    lambda r: [{"barcode": e["barcode"], "label": e["label"], "count": e["count"]} for e in r["to_sort"]]),
    ]
    entities += [CategoryDaysSensor(coordinator, cat) for cat in DAY_CATEGORIES]
    entities += [CategoryPercentSensor(coordinator, cat) for cat in PERCENT_CATEGORIES]
    async_add_entities(entities)
    track_kits(coordinator, entry, async_add_entities, lambda c, kit_id: [KitSensor(c, kit_id)])


class DaysCoveredSensor(ReadinessEntity, SensorEntity):
    _attr_name = "Days covered"
    _attr_icon = "mdi:shield-home"
    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "days_covered")

    @property
    def native_value(self) -> float | None:
        return self.result["days_covered"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self.result
        return {
            "target_days": r["target_days"],
            "recommended_days": r["recommended_days"],
            "profile": r["profile"],
            "target_met": r["target_met"],
            "weakest": r["weakest"],
        }


class ScoreSensor(ReadinessEntity, SensorEntity):
    _attr_name = "Score"
    _attr_icon = "mdi:gauge"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "score")

    @property
    def native_value(self) -> int:
        return self.result["score"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "categories": {k: {"status": v["status"], "days": v["days"], "coverage": round(100 * min(v["ratio"], 1))}
                           for k, v in self.result["categories"].items()}
        }


class CountSensor(ReadinessEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, key: str, name: str, icon: str, getter: Callable[[dict], list]) -> None:
        super().__init__(coordinator, key)
        self._attr_name = name
        self._attr_icon = icon
        self._getter = getter

    @property
    def native_value(self) -> int:
        return len(self._getter(self.result))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": self._getter(self.result)[:20]}


class _CategorySensor(ReadinessEntity, SensorEntity):
    def __init__(self, coordinator, category: str) -> None:
        super().__init__(coordinator, f"{category}")
        self._category = category
        self._attr_name = CATEGORIES[category]["label"]
        self._attr_icon = CATEGORIES[category]["icon"]

    @property
    def _cat(self) -> dict[str, Any] | None:
        return self.result["categories"].get(self._category)

    @property
    def available(self) -> bool:
        return super().available and self._cat is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cat = self._cat or {}
        reqs = [r for r in self.result["requirements"] if r["category"] == self._category]
        return {
            "status": cat.get("status"),
            "days": cat.get("days"),
            "coverage": round(100 * min(cat.get("ratio", 0), 1)),
            "requirements": [
                {
                    **{k: r[k] for k in ("name", "have", "required", "unit", "days", "status")},
                    **({"per_person": {c["name"]: c["days"] for c in r["per_consumer"]}} if r.get("per_consumer") else {}),
                }
                for r in reqs
            ],
        }


class CategoryDaysSensor(_CategorySensor):
    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator, category: str) -> None:
        super().__init__(coordinator, category)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{category}_days"
        self._attr_name = f"{CATEGORIES[category]['label']} days"

    @property
    def native_value(self) -> float | None:
        return (self._cat or {}).get("days")


class CategoryPercentSensor(_CategorySensor):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, category: str) -> None:
        super().__init__(coordinator, category)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{category}_coverage"
        self._attr_name = f"{CATEGORIES[category]['label']} coverage"

    @property
    def native_value(self) -> int | None:
        cat = self._cat
        return round(100 * min(cat["ratio"], 1)) if cat else None


class KitSensor(KitEntityMixin, ReadinessEntity, SensorEntity):
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, kit_id: str) -> None:
        super().__init__(coordinator, f"kit_{kit_id}")
        self._kit_id = kit_id
        kit = coordinator.kit(kit_id) or {}
        self._attr_icon = kit.get("icon") or "mdi:bag-checked"

    @property
    def name(self) -> str:
        return f"{(self.kit or {}).get('name', 'Kit')} ready"

    @property
    def native_value(self) -> int | None:
        kr = self.kit_result
        return kr["ready_pct"] if kr else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        kr = self.kit_result or {}
        return {
            "missing": [m["name"] for m in kr.get("missing", [])],
            "expired": [m["name"] for m in kr.get("expired", [])],
            "last_checked": kr.get("last_checked"),
            "next_check": kr.get("next_check"),
            "check_due": kr.get("check_due"),
        }
