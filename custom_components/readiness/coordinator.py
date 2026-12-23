"""Coordinator: owns the stored state, applies ops and re-runs the engine."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import engine, ops, regions
from .products import async_fetch_product, async_lookup_worker
from .const import (
    CONF_REGION,
    CONF_WARN_DAYS,
    DATA_DIR,
    DEFAULT_REGION,
    DEFAULT_WARN_DAYS,
    REGIONS_DIR,
    DOMAIN,
    SIGNAL_KITS_CHANGED,
    STORAGE_KEY,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def _load_json(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


class ReadinessStore(Store[dict[str, Any]]):
    """The household's data file (.storage/readiness).

    Private (only Home Assistant's user can read it - it holds names, phone
    numbers, addresses and medicines) and written atomically with an fsync, so
    a sudden power cut can't leave a half-written file. Format changes are
    numbered upgrades in ops.upgrade_state.
    """

    def __init__(self, hass: HomeAssistant, kit_data: dict[str, Any], plan_templates: dict[str, Any]) -> None:
        super().__init__(
            hass, STORAGE_VERSION, STORAGE_KEY, private=True, atomic_writes=True, minor_version=STORAGE_MINOR_VERSION
        )
        self._kit_data = kit_data
        self._plan_templates = plan_templates

    async def _async_migrate_func(self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]):
        defaults = ops.default_state(self._kit_data, dt_util.now().date())
        return ops.upgrade_state(old_data, old_major_version, old_minor_version, defaults, self._plan_templates)


class ReadinessCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """`data` is {"state": stored state, "result": engine output}."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(hours=1))
        self.entry = entry
        self._store: ReadinessStore  # created in async_load, once the upgrade defaults are loaded
        self._lock = asyncio.Lock()
        self._unsub_linked: Any = None
        self.state: dict[str, Any] = {}
        self.profiles: dict[str, Any] = {}
        self.catalogue: dict[str, Any] = {}
        self.kit_data: dict[str, Any] = {}
        self.generic_foods: dict[str, Any] = {}
        self.plan_templates: dict[str, Any] = {}
        self.base_templates: dict[str, Any] = {}
        self.packs: dict[str, dict[str, Any]] = {}
        self.region: dict[str, Any] = {}
        self.region_report: dict[str, Any] | None = None
        self._lookup_queue: asyncio.Queue[str] = asyncio.Queue()
        self._queued: set[str] = set()

    # ------------------------------------------------------------------ lifecycle

    async def async_load(self) -> None:
        (
            self.profiles, self.catalogue, self.kit_data, self.generic_foods, self.base_templates
        ) = await self.hass.async_add_executor_job(
            lambda: tuple(
                _load_json(f)
                for f in ("profiles.json", "catalogue.json", "kits.json", "generic_foods.json", "plan_templates.json")
            )
        )
        self.packs = await self.hass.async_add_executor_job(regions.load_packs, REGIONS_DIR)
        chosen = self.entry.options.get(CONF_REGION, DEFAULT_REGION)
        country = self.hass.config.country

        # Older files are upgraded and re-saved here. A plan that was never filled in
        # gets the region chosen under Configure, or Home Assistant's country.
        first = regions.resolve(self.packs, chosen, None, country)
        self._store = ReadinessStore(self.hass, self.kit_data, regions.render(self.base_templates, self.packs[first]))
        stored = await self._store.async_load()
        if stored is None:
            code = first
            pack = self.packs[code]
            profile = pack.get("profile_by_country", {}).get((country or "").upper(), pack.get("default_profile", "strictest"))
            if profile not in {p["id"] for p in self.profiles["profiles"]} | {"strictest"}:
                profile = "strictest"
            self.plan_templates = regions.render(self.base_templates, pack)
            self.state = ops.default_state(self.kit_data, dt_util.now().date(), self.plan_templates, profile)
            await self._store.async_save(self.state)
        else:
            self.state = stored
            plan = self.state.setdefault("plan", {})
            code = regions.resolve(self.packs, chosen, plan.get("region"), country)
            self.plan_templates = regions.render(self.base_templates, self.packs[code])
            if "radio" not in plan:  # added in 1.4, after this plan was filled in
                plan["radio"] = self.plan_templates.get("radio", "")
                await self._store.async_save(self.state)
            old_code = plan.get("region")
            if old_code != code:
                # Chosen under Configure: replace only what still matches the old region's defaults
                old = regions.render(self.base_templates, self.packs[old_code]) if old_code in self.packs else {}
                self.state["plan"], self.region_report = regions.switch_plan(plan, old, self.plan_templates, ops.new_id)
                _LOGGER.info("Readiness region changed %s -> %s: %s", old_code, code, self.region_report)
                await self._store.async_save(self.state)

        symbol = regions.apply_currency(self.profiles, self.catalogue, self.packs[code], self.hass.config.currency)
        self.region = regions.summary(self.packs[code], symbol)
        self._track_linked_entities()

    @callback
    def async_shutdown_listeners(self) -> None:
        if self._unsub_linked:
            self._unsub_linked()
            self._unsub_linked = None

    async def _async_update_data(self) -> dict[str, Any]:
        return self._compute()

    # ------------------------------------------------------------------ compute

    @property
    def warn_days(self) -> int:
        return int(self.entry.options.get(CONF_WARN_DAYS, DEFAULT_WARN_DAYS))

    def _resolved_state(self) -> dict[str, Any]:
        """State with linked-entity items' quantities read from Home Assistant."""
        items = []
        for item in self.state["items"]:
            entity_id = item.get("linked_entity")
            if entity_id:
                item = copy.deepcopy(item)
                st = self.hass.states.get(entity_id)
                try:
                    qty = float(st.state) * float(item.get("linked_factor") or 1) if st else 0.0
                except (TypeError, ValueError):
                    qty = 0.0
                item["batches"] = [{"id": "linked", "qty": max(qty, 0.0), "expires": None}]
                item["linked_state"] = st.state if st else None
            items.append(item)
        household = {**self.state["household"], "vehicles": self._resolved_vehicles()}
        return {**self.state, "household": household, "items": items}

    def _number(self, entity_id: str | None) -> tuple[float | None, str | None]:
        st = self.hass.states.get(entity_id) if entity_id else None
        try:
            return float(st.state), st.last_updated.isoformat()
        except (AttributeError, TypeError, ValueError):
            return None, None

    def _resolved_vehicles(self) -> list[dict[str, Any]]:
        """Cars with their battery % (and range) read from their sensors.

        Car APIs are cloud services and drop out - exactly when the power or
        internet is down - so the last good reading is kept and used instead,
        flagged as stale.
        """
        cache: dict[str, Any] = self.state.setdefault("vehicle_last", {})
        out = []
        for vehicle in self.state["household"].get("vehicles", []):
            vehicle = dict(vehicle)
            level, at = self._number(vehicle.get("battery_entity"))
            range_km, _ = self._number(vehicle.get("range_entity"))
            last = cache.get(vehicle["id"])
            if level is not None:
                if not last or last.get("level") != level or last.get("range_km") != range_km:
                    cache[vehicle["id"]] = {"level": level, "range_km": range_km, "at": at}
                    self._store.async_delay_save(lambda: self.state, 300)
                vehicle.update(level=level, level_at=at, range_km=range_km, stale=False)
            elif last:
                vehicle.update(level=last["level"], level_at=last["at"], range_km=last.get("range_km"), stale=True)
            else:
                vehicle.update(level=None, level_at=None, range_km=None, stale=True)
            out.append(vehicle)
        return out

    def _compute(self) -> dict[str, Any]:
        resolved = self._resolved_state()
        result = engine.evaluate(
            resolved, self.profiles, self.catalogue, dt_util.now().date(), self.warn_days, self.generic_foods
        )
        result["outage"] = self._outage_summary(result)
        # Generated shopping items whose shortfall is gone no longer need a "bought" marker
        live = {s["key"] for s in result["shopping"]}
        for key in [k for k in self.state["shopping_bought"] if k not in live]:
            self.state["shopping_bought"].pop(key)
        return {"state": resolved, "result": result}

    def _outage_summary(self, result: dict[str, Any]) -> dict[str, Any]:
        outage = self.state.get("outage", {})
        if not outage.get("active"):
            return {"active": False}
        started = dt_util.parse_datetime(outage["started"]) if outage.get("started") else dt_util.now()
        elapsed = (dt_util.now() - started).total_seconds() / 86400
        covered = result["days_covered"]
        plan = next((p for p in self.state["plan"].get("plans", []) if p["id"] == outage.get("plan_id")), None)
        return {
            "active": True,
            "plan_id": plan["id"] if plan else None,
            "plan_title": plan["title"] if plan else None,
            "done": list(outage.get("done") or []),
            "started": outage.get("started"),
            "day": int(elapsed) + 1,
            "elapsed_days": round(elapsed, 2),
            "elapsed_hours": round(elapsed * 24, 2),
            **self._step_times(plan, started, elapsed * 24, list(outage.get("done") or [])),
            # Stock is what's recorded now; if you've logged consumption this already reflects it
            "days_left": round(covered, 1) if covered is not None else None,
        }

    @staticmethod
    def _step_times(plan, started, elapsed_hours: float, done: list[str]) -> dict[str, Any]:
        """Timed steps of the plan being followed: the ones due now and the next one, with clock times."""
        sched = ops.step_schedule(plan, elapsed_hours, done)

        def row(step):
            at = started + timedelta(hours=step["after_hours"])
            return {"id": step["id"], "do": step.get("do", ""), "after_hours": step["after_hours"], "at": at.isoformat()}

        return {"steps_due": [row(st) for st in sched["due"]], "next_step": row(sched["next"]) if sched["next"] else None}

    # ------------------------------------------------------------------ mutations

    async def async_apply(self, op: str, data: dict[str, Any] | None = None) -> Any:
        """Apply an op, persist, recompute and push to every listener."""
        async with self._lock:
            now = dt_util.now()
            kits_before = {k["id"] for k in self.state["kits"]}
            new_state, result = ops.apply(
                self.state, op, data or {}, now.date(), now.isoformat(), self.kit_data, self.generic_foods
            )
            self.state = new_state
            await self._store.async_save(self.state)
            kits_after = {k["id"] for k in self.state["kits"]}

        if op.startswith(("item.", "household.")):
            self._track_linked_entities()
        if isinstance(result, dict) and result.get("lookup"):
            self._enqueue_lookup(result["barcode"])
        if kits_before != kits_after:
            self._remove_kit_entities(kits_before - kits_after)
            async_dispatcher_send(self.hass, SIGNAL_KITS_CHANGED)
        self.async_set_updated_data(self._compute())
        return result

    async def async_save_meta(self) -> None:
        """Persist bookkeeping (e.g. notification sent-log) without recomputing."""
        async with self._lock:
            await self._store.async_save(self.state)

    def _remove_kit_entities(self, kit_ids: set[str]) -> None:
        registry = er.async_get(self.hass)
        for entity in er.async_entries_for_config_entry(registry, self.entry.entry_id):
            if any(entity.unique_id.endswith(f"_kit_{kit_id}") for kit_id in kit_ids):
                registry.async_remove(entity.entity_id)

    def _track_linked_entities(self) -> None:
        self.async_shutdown_listeners()
        linked = {i["linked_entity"] for i in self.state["items"] if i.get("linked_entity")}
        for vehicle in self.state["household"].get("vehicles", []):
            linked.update(e for e in (vehicle.get("battery_entity"), vehicle.get("range_entity")) if e)
        linked = sorted(linked)
        if not linked:
            return

        @callback
        def _changed(event: Event) -> None:
            self.async_set_updated_data(self._compute())

        self._unsub_linked = async_track_state_change_event(self.hass, linked, _changed)

    # ------------------------------------------------------------------ product lookups

    @callback
    def async_start_lookups(self) -> None:
        """Background worker that fills in To sort entries from Open Food Facts."""
        session = async_get_clientsession(self.hass)

        async def lookup(code: str) -> dict[str, Any] | None:
            return await async_fetch_product(session, code)

        async def report(code: str, status: str, product: dict[str, Any] | None) -> None:
            self._queued.discard(code)
            await self.async_apply("barcode.lookup_result", {"barcode": code, "status": status, "product": product})

        self.entry.async_create_background_task(
            self.hass, async_lookup_worker(self._lookup_queue, lookup, report), "readiness product lookups"
        )
        # Anything scanned while offline (or before a restart) gets looked up now
        for code, entry in (self.state.get("barcodes") or {}).get("bucket", {}).items():
            if entry.get("lookup") in ("pending", "error"):
                self._enqueue_lookup(code)

    def _enqueue_lookup(self, code: str) -> None:
        if code not in self._queued:
            self._queued.add(code)
            self._lookup_queue.put_nowait(code)

    # ------------------------------------------------------------------ helpers

    def kit(self, kit_id: str) -> dict[str, Any] | None:
        return next((k for k in self.state["kits"] if k["id"] == kit_id), None)

    def kit_result(self, kit_id: str) -> dict[str, Any] | None:
        return next((k for k in self.data["result"]["kits"] if k["id"] == kit_id), None)
