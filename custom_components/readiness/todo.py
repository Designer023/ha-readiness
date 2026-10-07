"""Readiness to-do lists: shopping (generated + manual), maintenance tasks, one checklist per kit."""

from __future__ import annotations

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .engine import kit_item_active, kit_item_qty, parse_date
from .entity import KitEntityMixin, ReadinessEntity, track_kits

DONE = TodoItemStatus.COMPLETED
OPEN = TodoItemStatus.NEEDS_ACTION


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ShoppingTodo(coordinator), TasksTodo(coordinator)])
    track_kits(coordinator, entry, async_add_entities, lambda c, kit_id: [KitTodo(c, kit_id)])


class ShoppingTodo(ReadinessEntity, TodoListEntity):
    """Shortfalls are generated; ticking one marks it bought until the stock catches up."""

    _attr_name = "Shopping"
    _attr_icon = "mdi:cart"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "shopping")

    @property
    def todo_items(self) -> list[TodoItem]:
        bought = self.coordinator.state["shopping_bought"]
        items = [
            TodoItem(
                uid=f"auto:{s['key']}",
                summary=s["summary"],
                status=DONE if s["key"] in bought else OPEN,
                description="Bought - add it to stock in the Readiness panel" if s["key"] in bought else None,
            )
            for s in self.result["shopping"]
        ]
        items += [
            TodoItem(uid=s["id"], summary=s["summary"], status=TodoItemStatus(s["status"]), description=s.get("description"))
            for s in self.coordinator.state["shopping"]
        ]
        return items

    async def async_create_todo_item(self, item: TodoItem) -> None:
        await self.coordinator.async_apply("shopping.add", {"summary": item.summary, "description": item.description})

    async def async_update_todo_item(self, item: TodoItem) -> None:
        data = {"id": item.uid, "status": str(item.status)}
        if not item.uid.startswith("auto:"):
            data.update(summary=item.summary, description=item.description)
        await self.coordinator.async_apply("shopping.update", data)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        await self.coordinator.async_apply("shopping.delete", {"ids": uids})


class TasksTodo(ReadinessEntity, TodoListEntity):
    """Recurring maintenance. Completing a task schedules the next one, so it reopens."""

    _attr_name = "Maintenance"
    _attr_icon = "mdi:clipboard-clock"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
    )

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "tasks")

    @property
    def todo_items(self) -> list[TodoItem]:
        return [
            TodoItem(
                uid=t["id"],
                summary=t["name"],
                status=OPEN,
                due=parse_date(t.get("next_due")),
                description=f"Every {t['interval_days']} days" + (f" · last done {t['last_done']}" if t.get("last_done") else ""),
            )
            for t in self.result["tasks"]
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        data = {"name": item.summary}
        if item.due:
            data["next_due"] = item.due.isoformat()[:10]
        await self.coordinator.async_apply("task.save", data)

    async def async_update_todo_item(self, item: TodoItem) -> None:
        if item.status == DONE:
            await self.coordinator.async_apply("task.complete", {"id": item.uid})
            return
        task = next((t for t in self.coordinator.state["tasks"] if t["id"] == item.uid), None)
        if task is None:
            raise HomeAssistantError(f"Unknown task {item.uid}")
        data = {**task, "name": item.summary}
        if item.due:
            data["next_due"] = item.due.isoformat()[:10]
        await self.coordinator.async_apply("task.save", data)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        for uid in uids:
            await self.coordinator.async_apply("task.delete", {"id": uid})


class KitTodo(KitEntityMixin, ReadinessEntity, TodoListEntity):
    """A kit as a packing checklist - ticked means packed. Only in-season items are listed."""

    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
    )

    def __init__(self, coordinator, kit_id: str) -> None:
        super().__init__(coordinator, f"kit_{kit_id}")
        self._kit_id = kit_id
        self._attr_icon = (coordinator.kit(kit_id) or {}).get("icon") or "mdi:bag-checked"

    @property
    def name(self) -> str:
        return (self.kit or {}).get("name", "Kit")

    @property
    def todo_items(self) -> list[TodoItem]:
        kit = self.kit
        if kit is None:
            return []
        today = parse_date(self.result["today"])
        items = []
        for row in kit["items"]:
            if not kit_item_active(row, today):
                continue
            qty = kit_item_qty(kit, row)
            expires = parse_date(row.get("expires"))
            expired = expires is not None and expires < today
            desc = []
            if expires:
                desc.append(("EXPIRED " if expired else "Expires ") + expires.isoformat())
            if row.get("months"):
                desc.append("Seasonal")
            items.append(
                TodoItem(
                    uid=row["id"],
                    summary=f"{row['name']}" + (f" ×{qty}" if qty > 1 else ""),
                    status=DONE if row.get("packed") and not expired else OPEN,
                    description=" · ".join(desc) or None,
                )
            )
        return items

    async def async_create_todo_item(self, item: TodoItem) -> None:
        await self.coordinator.async_apply("kit.item", {"kit_id": self._kit_id, "name": item.summary})

    async def async_update_todo_item(self, item: TodoItem) -> None:
        await self.coordinator.async_apply(
            "kit.item", {"kit_id": self._kit_id, "item_id": item.uid, "packed": item.status == DONE}
        )

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        for uid in uids:
            await self.coordinator.async_apply("kit.item_delete", {"kit_id": self._kit_id, "item_id": uid})
