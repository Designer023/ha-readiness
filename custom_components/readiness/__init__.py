"""Readiness - household emergency preparedness.

Tracks whether the household (people and pets) can get through an N-day
outage against Nordic/EU/UK government guidance: water, food, heat, power,
medicines and the rest. Also covers grab bags and car kits, maintenance
tasks, notifications and a printable offline plan.

All state lives in one `.storage/readiness` document owned by the
coordinator. Every change goes through `ops.py` (from the sidebar panel over
websocket, services, to-do lists or mobile notification actions), then
`engine.py` recomputes everything.
"""

from __future__ import annotations

import hashlib
from typing import Any

import voluptuous as vol

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from . import printout, websocket
from .const import (
    DOMAIN,
    FRONTEND_DIR,
    FRONTEND_URL,
    PANEL_COMPONENT,
    PANEL_ICON,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PANEL_VERSION,
)
from .coordinator import ReadinessCoordinator
from .notifier import ReadinessNotifier
from .ops import OpError

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.TODO,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = ReadinessCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()

    notifier = ReadinessNotifier(hass, entry, coordinator)
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator
    hass.data[DOMAIN]["notifier"] = notifier

    await _async_register_frontend(hass)
    _register_services(hass, coordinator, notifier)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    notifier.async_start()
    coordinator.async_start_lookups()
    entry.async_on_unload(coordinator.async_shutdown_listeners)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        hass.data[DOMAIN].pop("notifier", None)
        frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
        for service in hass.services.async_services_for_domain(DOMAIN):
            hass.services.async_remove(DOMAIN, service)
    return unloaded


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_register_frontend(hass: HomeAssistant) -> None:
    # Static paths and websocket commands can only be registered once per HA run
    if not hass.data.get(f"{DOMAIN}_frontend_registered"):
        await hass.http.async_register_static_paths([StaticPathConfig(FRONTEND_URL, str(FRONTEND_DIR), False)])
        websocket.async_register(hass)
        printout.async_register(hass)
        hass.data[f"{DOMAIN}_frontend_registered"] = True

    # Version the module URL by its content so browsers never keep a stale panel
    digest = await hass.async_add_executor_job(
        lambda: hashlib.sha256((FRONTEND_DIR / "readiness-panel.js").read_bytes()).hexdigest()[:10]
    )
    if frontend.async_panel_exists(hass, PANEL_URL_PATH):
        frontend.async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_COMPONENT,
        module_url=f"{FRONTEND_URL}/readiness-panel.js?v={PANEL_VERSION}-{digest}",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        require_admin=False,
        config={},
    )


# --------------------------------------------------------------------------- services


def _iso(value: Any) -> str | None:
    """cv.date gives date objects; stored state uses ISO strings."""
    return value.isoformat() if value else None


def _find_by(rows: list[dict[str, Any]], ref: str, what: str) -> dict[str, Any]:
    ref_l = ref.strip().lower()
    for row in rows:
        if row["id"] == ref or row.get("name", "").lower() == ref_l:
            return row
    raise ServiceValidationError(f"No {what} matching '{ref}'")


def _register_services(hass: HomeAssistant, coordinator: ReadinessCoordinator, notifier: ReadinessNotifier) -> None:
    async def run(op: str, data: dict[str, Any]) -> Any:
        try:
            return await coordinator.async_apply(op, data)
        except OpError as err:
            raise ServiceValidationError(str(err)) from err

    def resolve_consumers(refs: list[str]) -> list[str]:
        household = coordinator.state["household"]
        return [_find_by(household["people"] + household["pets"], ref, "person or pet")["id"] for ref in refs]

    async def add_item(call: ServiceCall) -> dict[str, Any]:
        d = call.data
        preset = next((p for p in coordinator.catalogue["presets"] if p["name"].lower() == d["name"].lower()), None)
        base = dict(preset or {})
        base.update({k: v for k, v in d.items() if k in ("name", "category", "unit", "location", "provides")})
        for field in ("only_for", "not_for"):
            if d.get(field):
                base[field] = resolve_consumers(d[field])
        base["batches"] = [{"qty": d["quantity"], "expires": _iso(d.get("expires"))}] if d.get("quantity") else []
        result = await run("item.save", base)
        return {"id": result["id"]}

    async def restock(call: ServiceCall) -> None:
        item = _find_by(coordinator.state["items"], call.data["item"], "item")
        await run("item.adjust", {"id": item["id"], "delta": call.data["quantity"], "expires": _iso(call.data.get("expires"))})

    async def consume(call: ServiceCall) -> None:
        item = _find_by(coordinator.state["items"], call.data["item"], "item")
        await run("item.adjust", {"id": item["id"], "delta": -call.data["quantity"]})

    async def check_kit(call: ServiceCall) -> None:
        kit = _find_by(coordinator.state["kits"], call.data["kit"], "kit")
        await run("kit.check", {"id": kit["id"]})

    async def complete_task(call: ServiceCall) -> None:
        task = _find_by(coordinator.state["tasks"], call.data["task"], "task")
        await run("task.complete", {"id": task["id"]})

    async def start_outage(call: ServiceCall) -> None:
        await run("outage.start", {"note": call.data.get("note"), "plan_id": call.data.get("plan")})

    async def send_plan(call: ServiceCall) -> None:
        await notifier.async_send_plan(call.data.get("plan"))

    async def end_outage(call: ServiceCall) -> None:
        await run("outage.end", {"note": call.data.get("note")})

    async def log(call: ServiceCall) -> None:
        await run("outage.log", {"text": call.data["text"]})

    async def send_digest(call: ServiceCall) -> None:
        await notifier.async_send_digest(force=True)

    async def send_alerts(call: ServiceCall) -> None:
        await notifier.async_send_alerts()

    async def scan_barcode(call: ServiceCall) -> dict[str, Any]:
        """For pantry scanners and automations: sorted products go straight in, new ones to To sort."""
        result = await run("barcode.scan", {"barcode": call.data["barcode"], "mode": call.data["mode"]})
        return {k: v for k, v in result.items() if k != "lookup"}

    async def get_status(call: ServiceCall) -> dict[str, Any]:
        r = coordinator.data["result"]
        return {k: r[k] for k in ("days_covered", "target_days", "target_met", "score", "weakest", "categories", "shopping")}

    item_ref = {vol.Required("item"): cv.string}
    services = [
        ("add_item", add_item, {
            vol.Required("name"): cv.string,
            vol.Optional("quantity"): vol.Coerce(float),
            vol.Optional("expires"): cv.date,
            vol.Optional("category"): cv.string,
            vol.Optional("unit"): cv.string,
            vol.Optional("location"): cv.string,
            vol.Optional("provides"): dict,
            vol.Optional("only_for"): vol.All(cv.ensure_list, [cv.string]),
            vol.Optional("not_for"): vol.All(cv.ensure_list, [cv.string]),
        }, SupportsResponse.OPTIONAL),
        ("restock", restock, {**item_ref, vol.Required("quantity"): vol.Coerce(float), vol.Optional("expires"): cv.date}, None),
        ("consume", consume, {**item_ref, vol.Required("quantity"): vol.Coerce(float)}, None),
        ("check_kit", check_kit, {vol.Required("kit"): cv.string}, None),
        ("complete_task", complete_task, {vol.Required("task"): cv.string}, None),
        ("start_outage", start_outage, {vol.Optional("note"): cv.string, vol.Optional("plan"): cv.string}, None),
        ("send_plan", send_plan, {vol.Optional("plan"): cv.string}, None),
        ("end_outage", end_outage, {vol.Optional("note"): cv.string}, None),
        ("log", log, {vol.Required("text"): cv.string}, None),
        ("send_digest", send_digest, {}, None),
        ("send_alerts", send_alerts, {}, None),
        ("get_status", get_status, {}, SupportsResponse.ONLY),
        ("scan_barcode", scan_barcode, {
            vol.Required("barcode"): cv.string,
            vol.Optional("mode", default="add"): vol.In(["add", "use"]),
        }, SupportsResponse.OPTIONAL),
    ]
    for name, handler, schema, response in services:
        hass.services.async_register(
            DOMAIN, name, handler, schema=vol.Schema(schema), supports_response=response or SupportsResponse.NONE
        )
