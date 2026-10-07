"""Readiness buttons: send digest now, and "checked" per kit."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import KitEntityMixin, ReadinessEntity, track_kits


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([SendDigestButton(coordinator)])
    track_kits(coordinator, entry, async_add_entities, lambda c, kit_id: [KitCheckedButton(c, kit_id)])


class SendDigestButton(ReadinessEntity, ButtonEntity):
    _attr_name = "Send digest"
    _attr_icon = "mdi:email-fast"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "send_digest")

    async def async_press(self) -> None:
        await self.hass.data[DOMAIN]["notifier"].async_send_digest(force=True)


class KitCheckedButton(KitEntityMixin, ReadinessEntity, ButtonEntity):
    _attr_icon = "mdi:clipboard-check"

    def __init__(self, coordinator, kit_id: str) -> None:
        super().__init__(coordinator, f"kit_{kit_id}")
        self._kit_id = kit_id

    @property
    def name(self) -> str:
        return f"{(self.kit or {}).get('name', 'Kit')} checked"

    async def async_press(self) -> None:
        await self.coordinator.async_apply("kit.check", {"id": self._kit_id})
