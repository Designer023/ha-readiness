"""Websocket API for the Readiness panel: one subscription and one generic `apply`."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .engine import CATEGORIES, list_profiles
from .ops import OPS, OpError


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_apply)


def _coordinator(hass: HomeAssistant):
    return next(v for k, v in hass.data[DOMAIN].items() if k != "notifier")


def _meta(coordinator) -> dict[str, Any]:
    return {
        "profiles": list_profiles(coordinator.profiles),
        "profile_details": coordinator.profiles["profiles"],
        "notes": coordinator.profiles.get("notes", {}),
        "age_bands": coordinator.profiles["age_bands"],
        "pet_species": coordinator.profiles["pet_species"],
        "categories": CATEGORIES,
        "presets": coordinator.catalogue["presets"],
        "kit_templates": {k: {"label": v["label"], "icon": v.get("icon")} for k, v in coordinator.kit_data["templates"].items()},
        "plan_templates": coordinator.plan_templates,
        "region": coordinator.region,
        "regions": [{"code": c, "name": p.get("name", c)} for c, p in sorted(coordinator.packs.items())],
        "region_report": coordinator.region_report,
        "generic_foods": [
            {k: f.get(k) for k in ("key", "name", "category", "provides", "default_net", "shelf_days")}
            for f in coordinator.generic_foods.get("foods", [])
        ],
    }


def _payload(coordinator) -> dict[str, Any]:
    return {"state": coordinator.data["state"], "result": coordinator.data["result"]}


@websocket_api.websocket_command({vol.Required("type"): "readiness/subscribe"})
@websocket_api.async_response
async def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    coordinator = _coordinator(hass)

    @callback
    def _push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], _payload(coordinator)))

    connection.subscriptions[msg["id"]] = coordinator.async_add_listener(_push)
    connection.send_result(msg["id"])
    connection.send_message(websocket_api.event_message(msg["id"], {**_payload(coordinator), "meta": _meta(coordinator)}))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "readiness/apply",
        vol.Required("op"): vol.In(list(OPS)),
        vol.Optional("data", default={}): dict,
    }
)
@websocket_api.async_response
async def ws_apply(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        result = await _coordinator(hass).async_apply(msg["op"], msg["data"])
    except (OpError, KeyError, ValueError, TypeError) as err:
        connection.send_error(msg["id"], "invalid", str(err))
        return
    connection.send_result(msg["id"], result)
