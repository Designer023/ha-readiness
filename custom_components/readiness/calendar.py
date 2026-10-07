"""Readiness calendar: expiries, maintenance, kit checks and medicine reorders as all-day events."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .engine import parse_date
from .entity import ReadinessEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([ReadinessCalendar(hass.data[DOMAIN][entry.entry_id])])


class ReadinessCalendar(ReadinessEntity, CalendarEntity):
    _attr_name = "Calendar"
    _attr_icon = "mdi:calendar-shield"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "calendar")

    def _events(self) -> list[CalendarEvent]:
        state = self.coordinator.data["state"]
        result = self.result
        events: list[tuple[date, str, str]] = []

        for item in state["items"]:
            for batch in item.get("batches", []):
                exp = parse_date(batch.get("expires"))
                if exp:
                    events.append((exp, f"Expires: {item['name']} ×{batch['qty']:g}", f"stock:{batch['id']}"))
        for kit in state["kits"]:
            for row in kit["items"]:
                exp = parse_date(row.get("expires"))
                if exp and row.get("packed"):
                    events.append((exp, f"Expires ({kit['name']}): {row['name']}", f"kit:{row['id']}"))
        for kit in result["kits"]:
            events.append((parse_date(kit["next_check"]), f"Check {kit['name']}", f"kitcheck:{kit['id']}"))
        for task in state["tasks"]:
            due = parse_date(task.get("next_due"))
            if due:
                events.append((due, task["name"], f"task:{task['id']}"))
        for med in result["meds"]:
            events.append((parse_date(med["reorder_on"]), f"Reorder {med['name']} ({med['owner']})", f"med:{med['id']}"))

        return [
            CalendarEvent(start=day, end=day + timedelta(days=1), summary=summary, uid=uid)
            for day, summary, uid in sorted(events, key=lambda e: e[0])
            if day
        ]

    @property
    def event(self) -> CalendarEvent | None:
        today = dt_util.now().date()
        return next((e for e in self._events() if e.start >= today), None)

    async def async_get_events(self, hass: HomeAssistant, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        start, end = start_date.date(), end_date.date()
        return [e for e in self._events() if e.end > start and e.start <= end]
