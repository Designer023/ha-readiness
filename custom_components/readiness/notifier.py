"""Readiness notifications.

Once a day (at the configured alert time) every *new* problem - expiring or
expired stock, due tasks, kit checks, medicine reorders, dropping below
target - is bundled into one notification, and a `readiness_event` fires for
each so your own automations can react. A weekly digest summarises where you
stand. Each problem is sent once (tracked in state['sent']) unless it changes.

It only ever warns; nothing is changed automatically. Mobile app action
buttons (Done / Checked / Snooze) come back through `mobile_app_notification_action`.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import (
    ACTION_PREFIX,
    CONF_ALERT_TIME,
    CONF_DIGEST_WEEKDAY,
    CONF_MOBILE_SERVICES,
    CONF_NOTIFY_ENABLED,
    CONF_NOTIFY_ENTITIES,
    DEFAULT_ALERT_TIME,
    DEFAULT_DIGEST_WEEKDAY,
    DOMAIN,
    EVENT_READINESS,
    PANEL_URL_PATH,
)
from .coordinator import ReadinessCoordinator
from .ops import hours_label, plan_summary

_LOGGER = logging.getLogger(__name__)
SENT_RETENTION_DAYS = 180
OUTAGE_TICK = timedelta(minutes=5)
MAX_LINES = 8


class ReadinessNotifier:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator: ReadinessCoordinator) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator

    @callback
    def async_start(self) -> None:
        hour, minute, *_ = (int(p) for p in str(self.entry.options.get(CONF_ALERT_TIME, DEFAULT_ALERT_TIME)).split(":"))
        self.entry.async_on_unload(
            async_track_time_change(self.hass, self._async_daily, hour=hour, minute=minute, second=0)
        )
        self.entry.async_on_unload(self.hass.bus.async_listen("mobile_app_notification_action", self._async_action))
        self.entry.async_on_unload(async_track_time_interval(self.hass, self._async_outage_tick, OUTAGE_TICK))

    # ------------------------------------------------------------------ schedule

    async def _async_daily(self, now) -> None:
        await self.coordinator.async_refresh()
        await self.async_send_alerts()
        if str(now.weekday()) == str(self.entry.options.get(CONF_DIGEST_WEEKDAY, DEFAULT_DIGEST_WEEKDAY)):
            await self.async_send_digest()

    async def _async_outage_tick(self, now) -> None:
        """During an outage, tell phones as each timed step of the plan falls due (6 h, 24 h, 3 days...)."""
        if not (self.coordinator.state.get("outage") or {}).get("active"):
            return
        await self.coordinator.async_refresh()
        o = self.coordinator.data["result"].get("outage", {})
        sent: dict[str, str] = self.coordinator.state.setdefault("sent", {})
        fresh = [st for st in o.get("steps_due", []) if f"step:{o['started']}:{st['id']}" not in sent]
        if not fresh:
            return
        today = dt_util.now().date().isoformat()
        for st in fresh:
            key = f"step:{o['started']}:{st['id']}"
            sent[key] = today
            title = f"Outage: {hours_label(st['after_hours'])} in"
            self.hass.bus.async_fire(EVENT_READINESS, {"type": "outage_step", "key": key, "title": title, "text": st["do"]})
            await self._async_send(title, st["do"], [self._action("STEP_DONE", st["id"], "Done")])
        await self.coordinator.async_save_meta()

    # ------------------------------------------------------------------ alerts

    def collect_alerts(self) -> list[dict[str, Any]]:
        """Every current problem as {key, type, title, text, action?}."""
        r = self.coordinator.data["result"]
        out: list[dict[str, Any]] = []

        if not r["target_met"] and r["weakest"]:
            w = r["weakest"]
            days = f"{w['days']:g} of {r['target_days']} days" if w["days"] is not None else f"{round(100 * w['ratio'])}%"
            who = f" for {w['limited_to']}" if w.get("limited_to") else ""
            out.append({"key": f"below:{w['key']}", "type": "below_target", "title": "Below your preparedness target",
                        "text": f"{w['name']}{who} is your weakest link ({days})."})
        for e in r["expired"]:
            ref = e.get("batch_id") or e["item_id"]
            out.append({"key": f"expired:{ref}", "type": "expired", "title": "Expired",
                        "text": f"{e['name']}{' in ' + e['kit'] if e.get('kit') else ''} expired {e['expires']}."})
        for e in r["expiring"]:
            ref = e.get("batch_id") or e["item_id"]
            stage = 7 if e["days_left"] <= 7 else 30
            out.append({"key": f"exp:{ref}:{stage}", "type": "expiring", "title": "Expiring soon",
                        "text": f"{e['name']}{' in ' + e['kit'] if e.get('kit') else ''} expires in {e['days_left']} days - use it and restock."})
        for t in r["tasks_due"]:
            out.append({"key": f"task:{t['id']}:{t['next_due']}", "type": "task_due", "title": "Preparedness task due",
                        "text": t["name"], "action": ("TASK_DONE", t["id"], "Done")})
        for m in r["meds"]:
            if m["reorder_due"]:
                out.append({"key": f"med:{m['id']}:{m['reorder_on']}", "type": "med_reorder", "title": "Reorder medicine",
                            "text": f"{m['name']} for {m['owner']}: {m['days']:g} days left."})
        for k in r["kits"]:
            if k["check_due"]:
                out.append({"key": f"kitcheck:{k['id']}:{k['next_check']}", "type": "kit_check", "title": "Check your kit",
                            "text": f"{k['name']} is due a check ({k['ready_pct']}% packed).",
                            "action": ("KIT_CHECKED", k["id"], "Checked")})
        for c in r["checks_due"]:
            out.append({"key": f"check:{c['item_id']}:{c['due']}", "type": "item_check", "title": "Check item",
                        "text": f"Check {c['name']} (charge / test / inspect).",
                        "action": ("ITEM_CHECKED", c["item_id"], "Checked")})
        o = r.get("outage", {})
        if o.get("active"):
            left = f"{o['days_left']:g} days of supplies recorded" if o.get("days_left") is not None else ""
            out.append({"key": f"outage:{o['started']}:{o['day']}", "type": "outage_day", "title": f"Outage day {o['day']}",
                        "text": f"{left}. Log what you've used so the numbers stay honest."})
        return out

    async def async_send_alerts(self) -> None:
        state = self.coordinator.state
        today = dt_util.now().date()
        sent: dict[str, str] = state.setdefault("sent", {})
        snoozed: dict[str, str] = state.setdefault("snoozed", {})
        result = self.coordinator.data["result"]

        if result["target_met"]:
            for key in [k for k in sent if k.startswith("below:")]:
                sent.pop(key)
        cutoff = (today - timedelta(days=SENT_RETENTION_DAYS)).isoformat()
        for key in [k for k, v in sent.items() if v < cutoff]:
            sent.pop(key)
        for key in [k for k, v in snoozed.items() if v <= today.isoformat()]:
            snoozed.pop(key)

        fresh = [a for a in self.collect_alerts() if a["key"] not in sent and a["key"] not in snoozed]
        if not fresh:
            await self.coordinator.async_save_meta()
            return

        for alert in fresh:
            sent[alert["key"]] = today.isoformat()
            self.hass.bus.async_fire(EVENT_READINESS, {k: alert[k] for k in ("type", "key", "title", "text")})

        if len(fresh) == 1:
            a = fresh[0]
            actions = [self._action(*a["action"])] if a.get("action") else []
            actions.append({"action": f"{ACTION_PREFIX}_SNOOZE::{a['key']}", "title": "Snooze 7 days"})
            await self._async_send(a["title"], a["text"], actions)
        else:
            lines = [f"• {a['text']}" for a in fresh[:MAX_LINES]]
            if len(fresh) > MAX_LINES:
                lines.append(f"…and {len(fresh) - MAX_LINES} more")
            await self._async_send(f"Readiness: {len(fresh)} things need attention", "\n".join(lines), [])
        await self.coordinator.async_save_meta()

    async def async_send_plan(self, ref: str | None = None) -> None:
        """Push a plan's steps, the meeting order and check-in times to phones while the network works."""
        state = self.coordinator.state
        plans = state["plan"].get("plans", [])
        ref = ref or (state.get("outage") or {}).get("plan_id")
        plan = next((p for p in plans if ref and (p["id"] == ref or p["title"].lower() == str(ref).lower())), None)
        if plan is None and plans and not ref:
            plan = plans[0]
        title = f"Plan: {plan['title']}" if plan else "Our muster plan"
        await self._async_send(title, "\n".join(plan_summary(state, plan)) or "No plan written yet.", [], force=True)

    async def async_send_digest(self, force: bool = False) -> None:
        r = self.coordinator.data["result"]
        covered = r["days_covered"]
        head = (
            f"{covered:g} of {r['target_days']} days covered · score {r['score']}%"
            if covered is not None
            else f"Add your household to get started · score {r['score']}%"
        )
        lines = [head]
        if r["weakest"] and not r["target_met"]:
            who = f" for {r['weakest']['limited_to']}" if r["weakest"].get("limited_to") else ""
            lines.append(f"Weakest link: {r['weakest']['name']}{who}")
        shop = [s["summary"] for s in r["shopping"] if s["category"] != "kit"][:3]
        if shop:
            lines.append("Top to buy: " + "; ".join(shop))
        if r["expiring"] or r["expired"]:
            lines.append(f"{len(r['expiring'])} expiring soon, {len(r['expired'])} expired")
        if r["tasks_due"]:
            lines.append(f"{len(r['tasks_due'])} maintenance task(s) due")
        kits = [f"{k['name']} {k['ready_pct']}%" for k in r["kits"]]
        if kits:
            lines.append("Kits: " + ", ".join(kits))
        title = "✅ Readiness weekly" if r["target_met"] else "Readiness weekly"
        await self._async_send(title, "\n".join(lines), [], force=force)

    # ------------------------------------------------------------------ delivery

    @staticmethod
    def _action(kind: str, ref: str, title: str) -> dict[str, str]:
        return {"action": f"{ACTION_PREFIX}_{kind}::{ref}", "title": title}

    async def _async_send(self, title: str, message: str, actions: list[dict[str, str]], force: bool = False) -> None:
        opts = self.entry.options
        if not force and not opts.get(CONF_NOTIFY_ENABLED, True):
            return
        mobile = opts.get(CONF_MOBILE_SERVICES) or []
        entities = [e for e in opts.get(CONF_NOTIFY_ENTITIES) or [] if self.hass.states.get(e)]
        try:
            if mobile:
                data = {"url": f"/{PANEL_URL_PATH}", "clickAction": f"/{PANEL_URL_PATH}", "group": DOMAIN,
                        "tag": f"{DOMAIN}-{title}"}
                if actions:
                    data["actions"] = actions
                for service in mobile:
                    await self.hass.services.async_call(
                        "notify", service, {"title": title, "message": message, "data": data}, blocking=True
                    )
            elif entities:
                await self.hass.services.async_call(
                    "notify", "send_message", {"entity_id": entities, "title": title, "message": message}, blocking=True
                )
            else:
                _LOGGER.debug("No notification targets configured; skipped %s", title)
        except Exception:  # noqa: BLE001 - one bad target shouldn't break the daily run
            _LOGGER.exception("Readiness notification failed")

    async def _async_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if not action.startswith(f"{ACTION_PREFIX}_") or "::" not in action:
            return
        kind, ref = action[len(ACTION_PREFIX) + 1 :].split("::", 1)
        ops = {
            "TASK_DONE": ("task.complete", {"id": ref}),
            "KIT_CHECKED": ("kit.check", {"id": ref}),
            "ITEM_CHECKED": ("item.check", {"id": ref}),
            "SNOOZE": ("snooze", {"key": ref, "days": 7}),
            "STEP_DONE": ("outage.step", {"step_id": ref, "done": True}),
        }
        if kind not in ops:
            return
        try:
            await self.coordinator.async_apply(*ops[kind])
        except ValueError as err:
            _LOGGER.warning("Readiness action %s failed: %s", action, err)
