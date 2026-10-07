"""Shared base entity and device grouping for Readiness."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import ReadinessCoordinator


def device_info_for(entry: ConfigEntry) -> DeviceInfo:
    """One virtual device so every Readiness entity groups together."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=NAME,
        manufacturer=NAME,
        model="Household preparedness",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=f"homeassistant://{DOMAIN}",  # opens the sidebar panel
    )


class ReadinessEntity(CoordinatorEntity[ReadinessCoordinator]):
    """Base entity: unique_id is `<entry>_<key>`, entity_id is `<platform>.readiness_<key>`."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ReadinessCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"
        self._attr_device_info = device_info_for(coordinator.entry)
        self._key = key

    @property
    def result(self) -> dict:
        return self.coordinator.data["result"]


class KitEntityMixin:
    """Shared kit lookup for per-kit entities (unique_id ends with `_kit_<id>`)."""

    coordinator: ReadinessCoordinator
    _kit_id: str

    @property
    def kit(self) -> dict | None:
        return self.coordinator.kit(self._kit_id)

    @property
    def kit_result(self) -> dict | None:
        return self.coordinator.kit_result(self._kit_id)

    @property
    def available(self) -> bool:
        return super().available and self.kit is not None  # type: ignore[misc]


def track_kits(coordinator, entry, async_add_entities, factory) -> None:
    """Add entities for every kit now, and for kits created later."""
    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect

    from .const import SIGNAL_KITS_CHANGED

    known: set[str] = set()

    @callback  # must run in the event loop: async_add_entities isn't thread-safe
    def _sync() -> None:
        new = [k for k in coordinator.state["kits"] if k["id"] not in known]
        known.intersection_update(k["id"] for k in coordinator.state["kits"])
        if not new:
            return
        entities = []
        for kit in new:
            known.add(kit["id"])
            entities.extend(factory(coordinator, kit["id"]))
        async_add_entities(entities)

    _sync()
    entry.async_on_unload(async_dispatcher_connect(coordinator.hass, SIGNAL_KITS_CHANGED, _sync))
