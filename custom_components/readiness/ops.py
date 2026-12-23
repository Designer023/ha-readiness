"""State mutations for Readiness.

Every change - from the panel (websocket), a service call, a to-do list or a
mobile notification action - goes through one of these functions, which
mutate the stored state dict in place. No Home Assistant imports, so they can
be tested alongside engine.py.
"""

from __future__ import annotations

import copy
import uuid
from datetime import date, timedelta
from typing import Any, Callable

from .barcode import generic_food, label_of, normalise_barcode, suggest
from .engine import item_quantity, parse_date

HOUSEHOLD_KEYS = ("target_days", "profile", "people", "pets", "devices", "vehicles")


# Filled in from the car's sensors on every recompute (see coordinator)
VEHICLE_LIVE_KEYS = ("level", "level_at", "stale", "range_km")


class OpError(ValueError):
    """Raised for invalid op payloads (surfaced to the caller)."""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def next_anchor(anchor: str, today: date) -> date:
    """Next occurrence (today or later) of an MM-DD anchor."""
    month, day = (int(p) for p in anchor.split("-"))
    candidate = date(today.year, month, day)
    return candidate if candidate >= today else date(today.year + 1, month, day)


def default_state(kit_data: dict[str, Any], today: date, plan_templates: dict[str, Any] | None = None,
                  profile: str = "strictest") -> dict[str, Any]:
    tasks = []
    for tpl in kit_data.get("tasks", []):
        due = next_anchor(tpl["anchor"], today) if tpl.get("anchor") else today + timedelta(days=14)
        tasks.append({"id": new_id(), "name": tpl["name"], "icon": tpl.get("icon"),
                      "interval_days": tpl["interval_days"], "anchor": tpl.get("anchor"),
                      "next_due": due.isoformat(), "last_done": None})
    state = {
        "household": {"target_days": 7, "profile": profile, "people": [], "pets": [], "devices": [], "vehicles": []},
        "items": [],
        "kits": [],
        "tasks": tasks,
        "plan": {"locations": [], "notes": ""},
        "outage": {"active": False, "started": None, "ended": None, "log": []},
        "shopping": [],
        "shopping_bought": {},
        "snoozed": {},
        "sent": {},
        "barcodes": {"known": {}, "ignored": {}, "bucket": {}},
        "vehicle_last": {},
    }
    if plan_templates is not None:
        # A new install starts with its region's numbers and the default muster wording
        state["plan"] = migrate_plan(state["plan"], plan_templates)
        state["plan"]["region"] = plan_templates.get("region")
    return state


def _find(rows: list[dict[str, Any]], row_id: str, what: str) -> dict[str, Any]:
    for row in rows:
        if row.get("id") == row_id:
            return row
    raise OpError(f"Unknown {what}: {row_id}")


def _num(value: Any, default: float = 0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _with_ids(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out = []
    for row in rows or []:
        row = dict(row)
        row.setdefault("id", new_id())
        if not row["id"]:
            row["id"] = new_id()
        out.append(row)
    return out


# --------------------------------------------------------------------------- household


def household_update(state, data, today):
    household = state["household"]
    for key in HOUSEHOLD_KEYS:
        if key not in data:
            continue
        value = data[key]
        if key == "target_days":
            value = max(1, min(90, int(_num(value, 7))))
        if key in ("people", "pets"):
            value = _with_ids(value)
            for owner in value:
                owner["meds"] = _with_ids(owner.get("meds"))
                owner["staples"] = _with_ids(owner.get("staples"))
        if key in ("devices", "vehicles"):
            value = _with_ids(value)
        if key == "vehicles":
            # Live battery readings are resolved by the coordinator, never stored here
            value = [{k: v for k, v in row.items() if k not in VEHICLE_LIVE_KEYS} for row in value]
        household[key] = value


# --------------------------------------------------------------------------- items


def _id_list(value) -> list[str]:
    """De-duplicated list of person/pet ids, order kept."""
    out: list[str] = []
    for ref in value or []:
        if ref and ref not in out:
            out.append(str(ref))
    return out


def _normalise_batches(batches):
    out = []
    for batch in _with_ids(batches):
        qty = _num(batch.get("qty"))
        if qty <= 0:
            continue
        row = {"id": batch["id"], "qty": qty, "expires": batch.get("expires") or None}
        # Scanned products: which barcode, a label, and what one pack provides
        for key in ("barcode", "label", "provides"):
            if batch.get(key):
                row[key] = batch[key]
        out.append(row)
    return out


def item_save(state, data, today):
    if not data.get("name"):
        raise OpError("Item needs a name")
    row = {
        "id": data.get("id") or new_id(),
        "name": data["name"],
        "category": data.get("category") or "food",
        "unit": data.get("unit") or "pcs",
        "provides": {k: _num(v) for k, v in (data.get("provides") or {}).items() if _num(v)},
        "batches": _normalise_batches(data.get("batches")),
        "location": data.get("location") or "",
        "notes": data.get("notes") or "",
        "check_days": int(_num(data.get("check_days"))) or None,
        "last_checked": data.get("last_checked"),
        "shelf_days": int(_num(data.get("shelf_days"))) or None,
        "linked_entity": data.get("linked_entity") or None,
        "linked_factor": _num(data.get("linked_factor"), 1) or 1,
        # Who eats this (see engine.eligible): exclusive, excluded, and opted-in selective eaters
        "only_for": _id_list(data.get("only_for")),
        "not_for": _id_list(data.get("not_for")),
        "also_for": _id_list(data.get("also_for")),
        # Power: "usb" (USB/12 V only) or "ac" (has mains sockets, runs appliances)
        "output": data.get("output") if data.get("output") in ("usb", "ac") else None,
        # Generic food this item is (e.g. "rice"), so scanned products can be suggested into it
        "generic": data.get("generic") or None,
    }
    for i, existing in enumerate(state["items"]):
        if existing["id"] == row["id"]:
            state["items"][i] = row
            return {"id": row["id"]}
    state["items"].append(row)
    return {"id": row["id"]}


def item_delete(state, data, today):
    state["items"] = [i for i in state["items"] if i["id"] != data["id"]]


def item_adjust(state, data, today):
    """Add a batch (delta > 0) or consume FIFO by expiry (delta < 0)."""
    item = _find(state["items"], data["id"], "item")
    delta = _num(data.get("delta"))
    if delta > 0:
        expires = data.get("expires") or None
        if expires is None and item.get("shelf_days") and data.get("auto_expiry", True):
            expires = (today + timedelta(days=item["shelf_days"])).isoformat()
        for batch in item["batches"]:
            if batch.get("expires") == expires:
                batch["qty"] = _num(batch["qty"]) + delta
                return
        item["batches"].append({"id": new_id(), "qty": delta, "expires": expires})
        return
    remaining = -delta
    order = sorted(item["batches"], key=lambda b: parse_date(b.get("expires")) or date.max)
    for batch in order:
        if remaining <= 0:
            break
        take = min(_num(batch["qty"]), remaining)
        batch["qty"] = _num(batch["qty"]) - take
        remaining -= take
    item["batches"] = [b for b in item["batches"] if _num(b["qty"]) > 0]


def item_check(state, data, today):
    for item_id in data.get("ids") or [data["id"]]:
        _find(state["items"], item_id, "item")["last_checked"] = today.isoformat()


# --------------------------------------------------------------------------- kits


def kit_create(state, data, today, kit_data):
    template_id = data.get("template") or "custom"
    template = kit_data["templates"].get(template_id)
    if template is None:
        raise OpError(f"Unknown kit template: {template_id}")
    kit = {
        "id": new_id(),
        "name": data.get("name") or template["label"],
        "type": template_id,
        "icon": template.get("icon"),
        "owner_id": data.get("owner_id"),
        "seats": int(_num(data.get("seats"), 5)) if template_id == "car" else None,
        "check_days": template.get("check_days", 90),
        "last_checked": None,
        "items": [
            {"id": new_id(), "name": t["name"], "qty": t.get("qty", 1), "per_seat": t.get("per_seat", False),
             "months": t.get("months"), "track_expiry": t.get("expiry", False), "packed": False, "expires": None}
            for t in template["items"]
        ],
    }
    state["kits"].append(kit)
    return {"id": kit["id"]}


def kit_save(state, data, today):
    kit = _find(state["kits"], data["id"], "kit")
    for key in ("name", "seats", "check_days", "owner_id", "icon"):
        if key in data:
            kit[key] = data[key]
    if "items" in data:
        kit["items"] = _with_ids(data["items"])


def kit_delete(state, data, today):
    state["kits"] = [k for k in state["kits"] if k["id"] != data["id"]]


def kit_item(state, data, today):
    """Patch one kit item, or add it when no item_id is given."""
    kit = _find(state["kits"], data["kit_id"], "kit")
    if not data.get("item_id"):
        if not data.get("name"):
            raise OpError("Kit item needs a name")
        row = {"id": new_id(), "name": data["name"], "qty": int(_num(data.get("qty"), 1)), "per_seat": False,
               "months": data.get("months"), "track_expiry": bool(data.get("expires")),
               "packed": bool(data.get("packed")), "expires": data.get("expires") or None}
        kit["items"].append(row)
        return {"id": row["id"]}
    row = _find(kit["items"], data["item_id"], "kit item")
    for key in ("name", "qty", "packed", "expires", "months", "per_seat", "track_expiry"):
        if key in data:
            row[key] = data[key]
    if row.get("expires") == "":
        row["expires"] = None
    return {"id": row["id"]}


def kit_item_delete(state, data, today):
    kit = _find(state["kits"], data["kit_id"], "kit")
    kit["items"] = [i for i in kit["items"] if i["id"] != data["item_id"]]


def kit_check(state, data, today):
    kit = _find(state["kits"], data["id"], "kit")
    kit["last_checked"] = today.isoformat()


# --------------------------------------------------------------------------- tasks


def task_save(state, data, today):
    if not data.get("name"):
        raise OpError("Task needs a name")
    interval = max(1, int(_num(data.get("interval_days"), 90)))
    row = {
        "id": data.get("id") or new_id(),
        "name": data["name"],
        "icon": data.get("icon") or "mdi:checkbox-marked-circle-outline",
        "interval_days": interval,
        "anchor": data.get("anchor") or None,
        "next_due": data.get("next_due") or (today + timedelta(days=interval)).isoformat(),
        "last_done": data.get("last_done"),
        # One-off tasks (e.g. "Ask the phone provider for the free power-cut backup") disappear when done
        "once": bool(data.get("once")),
    }
    for i, existing in enumerate(state["tasks"]):
        if existing["id"] == row["id"]:
            state["tasks"][i] = row
            return {"id": row["id"]}
    state["tasks"].append(row)
    return {"id": row["id"]}


def task_delete(state, data, today):
    state["tasks"] = [t for t in state["tasks"] if t["id"] != data["id"]]


def task_complete(state, data, today):
    task = _find(state["tasks"], data["id"], "task")
    if task.get("once"):
        state["tasks"] = [t for t in state["tasks"] if t["id"] != task["id"]]
        return
    task["last_done"] = today.isoformat()
    if task.get("anchor"):
        # Done early still counts for this cycle, so roll past the current due date
        current = parse_date(task.get("next_due")) or today
        task["next_due"] = next_anchor(task["anchor"], max(today, current) + timedelta(days=1)).isoformat()
    else:
        task["next_due"] = (today + timedelta(days=int(task["interval_days"]))).isoformat()


def task_snooze(state, data, today):
    task = _find(state["tasks"], data["id"], "task")
    days = int(_num(data.get("days"), 7))
    current = parse_date(task.get("next_due")) or today
    task["next_due"] = (max(current, today) + timedelta(days=days)).isoformat()


# --------------------------------------------------------------------------- barcodes


def _barcodes(state):
    """{"known": barcode -> mapping, "ignored": barcode -> label, "bucket": barcode -> waiting scans}"""
    bc = state.setdefault("barcodes", {})
    for key in ("known", "ignored", "bucket"):
        bc.setdefault(key, {})
    return bc


def _code(data):
    code = normalise_barcode(data.get("barcode"))
    if not code:
        raise OpError("That doesn't look like a barcode")
    return code


def _scan_expiry(item, known, today, generic_foods):
    """Barcodes carry no dates, so guess from shelf life (the item's, else the generic food's)."""
    food = generic_food(generic_foods, (known or {}).get("generic") or item.get("generic"))
    days = item.get("shelf_days") or (food or {}).get("shelf_days")
    return (today + timedelta(days=int(days))).isoformat() if days else None


def _add_packs(item, code, count, expires, known):
    for batch in item["batches"]:
        if batch.get("barcode") == code and batch.get("expires") == expires:
            batch["qty"] = _num(batch["qty"]) + count
            return batch
    batch = {"id": new_id(), "qty": count, "expires": expires, "barcode": code, "label": known.get("label") or code}
    if known.get("provides"):
        batch["provides"] = dict(known["provides"])
    item["batches"].append(batch)
    return batch


def _take_pack(item, code):
    """Use one pack: this product's oldest first, then the item's oldest."""
    def oldest(batches):
        return sorted(batches, key=lambda b: parse_date(b.get("expires")) or date.max)

    candidates = oldest([b for b in item["batches"] if b.get("barcode") == code and _num(b.get("qty")) > 0])
    candidates += oldest([b for b in item["batches"] if b.get("barcode") != code and _num(b.get("qty")) > 0])
    if not candidates:
        return None
    batch = candidates[0]
    taken = {k: batch.get(k) for k in ("barcode", "label", "provides", "expires")}
    batch["qty"] = _num(batch["qty"]) - 1
    item["batches"] = [b for b in item["batches"] if _num(b["qty"]) > 0]
    return taken


def barcode_scan(state, data, today, generic_foods):
    """One scan. Sorted products go straight in (or out); new ones wait in the To sort bucket."""
    code = _code(data)
    mode = "use" if data.get("mode") == "use" else "add"
    bc = _barcodes(state)
    if code in bc["ignored"]:
        return {"result": "ignored", "barcode": code, "label": bc["ignored"][code].get("label") or code}

    known = bc["known"].get(code)
    item = next((i for i in state["items"] if known and i["id"] == known.get("item_id")), None)
    if known and item is None:
        bc["known"].pop(code)  # its item was deleted - sort it again
        known = None

    if known:
        base = {"barcode": code, "item_id": item["id"], "item_name": item["name"], "label": known.get("label") or code}
        if mode == "use":
            taken = _take_pack(item, code)
            if taken is None:
                return {**base, "result": "not_in_stock", "packs": 0}
            return {**base, "result": "used", "packs": item_quantity(item, today), "expires": taken["expires"]}
        batch = _add_packs(item, code, 1, _scan_expiry(item, known, today, generic_foods), known)
        return {**base, "result": "added", "packs": item_quantity(item, today), "expires": batch["expires"]}

    entry = bc["bucket"].get(code)
    new = entry is None
    if new:
        entry = bc["bucket"][code] = {"count": 0, "first_seen": today.isoformat(), "lookup": "pending", "product": None}
    if mode == "add":
        entry["count"] += 1
    entry["last_seen"] = today.isoformat()
    return {
        "result": "queued" if mode == "add" else "unknown",
        "barcode": code,
        "count": entry["count"],
        "new": new,
        "label": label_of(entry.get("product")) or code,
        # The coordinator looks the product up in the background when this is set
        "lookup": entry.get("lookup") in ("pending", "error"),
    }


def barcode_assign(state, data, today, generic_foods):
    """Sort a product once: into an item (or a new one) with what a pack provides - or ignore it.

    Whatever was waiting in the bucket (e.g. x3) is added as stock, and the
    barcode goes straight in from then on.
    """
    code = _code(data)
    bc = _barcodes(state)
    entry = bc["bucket"].get(code) or {}
    product = entry.get("product")
    label = (data.get("label") or "").strip() or label_of(product) or code

    if data.get("ignore"):
        bc["ignored"][code] = {"label": label, "at": today.isoformat()}
        bc["known"].pop(code, None)
        bc["bucket"].pop(code, None)
        return {"result": "ignored", "barcode": code}

    per_pack = {k: _num(v) for k, v in (data.get("provides") or {}).items() if _num(v) > 0}
    generic = data.get("generic") or (suggest(product, generic_foods)["generic"] if product else None)
    item = next((i for i in state["items"] if i["id"] == data.get("item_id")), None)
    if item is None:
        new_item = data.get("new_item") or {}
        food = generic_food(generic_foods, new_item.get("generic") or generic)
        name = (new_item.get("name") or (food or {}).get("name") or label).strip()
        item = {
            "id": new_id(), "name": name, "category": new_item.get("category") or (food or {}).get("category") or "food",
            "unit": "pack", "provides": dict(per_pack), "batches": [], "location": "", "notes": "",
            "check_days": None, "last_checked": None, "shelf_days": (food or {}).get("shelf_days"),
            "linked_entity": None, "linked_factor": 1, "only_for": [], "not_for": [], "also_for": [],
            "output": None, "generic": (food or {}).get("key"),
        }
        state["items"].append(item)

    known = {"item_id": item["id"], "provides": per_pack, "label": label, "generic": generic, "added": today.isoformat()}
    bc["known"][code] = known
    bc["ignored"].pop(code, None)
    count = int(_num(data.get("count"), entry.get("count", 0)))
    if count > 0:
        _add_packs(item, code, count, _scan_expiry(item, known, today, generic_foods), known)
    bc["bucket"].pop(code, None)
    return {"result": "assigned", "barcode": code, "item_id": item["id"], "item_name": item["name"], "count": count}


def barcode_forget(state, data, today):
    bc = _barcodes(state)
    code = _code(data)
    bc["known"].pop(code, None)
    bc["ignored"].pop(code, None)


def barcode_unscan(state, data, today, generic_foods):
    """Undo a scan from the session log."""
    code = _code(data)
    bc = _barcodes(state)
    result = data.get("result")
    if result == "queued":
        entry = bc["bucket"].get(code)
        if entry:
            entry["count"] = max(0, entry.get("count", 0) - 1)
            if entry["count"] == 0 and data.get("new"):
                bc["bucket"].pop(code)
        return
    known = bc["known"].get(code)
    item = next((i for i in state["items"] if known and i["id"] == known.get("item_id")), None)
    if item is None:
        return
    if result == "added":
        for batch in item["batches"]:
            if batch.get("barcode") == code and batch.get("expires") == data.get("expires"):
                batch["qty"] = _num(batch["qty"]) - 1
                break
        item["batches"] = [b for b in item["batches"] if _num(b["qty"]) > 0]
    elif result == "used":
        _add_packs(item, code, 1, data.get("expires"), known)


def barcode_lookup_result(state, data, today):
    entry = _barcodes(state)["bucket"].get(_code(data))
    if entry is not None:
        entry["lookup"] = data.get("status") or "error"
        if data.get("product"):
            entry["product"] = data["product"]


def barcode_retry(state, data, today):
    entry = _barcodes(state)["bucket"].get(_code(data))
    if entry is None:
        raise OpError("That barcode isn't waiting to be sorted")
    entry["lookup"] = "pending"
    return {"lookup": True, "barcode": _code(data)}


# --------------------------------------------------------------------------- plan / outage / shopping


PLAN_LISTS = ("numbers", "circle", "places", "locations")


def _text_list(values) -> list[str]:
    return [str(v).strip() for v in values or [] if str(v or "").strip()]


def _checkins(value) -> dict[str, Any]:
    value = value or {}
    return {
        "start": value.get("start") or "10:00",
        "end": value.get("end") or "18:00",
        "every_hours": max(1, int(_num(value.get("every_hours"), 4))),
        "window_min": max(1, int(_num(value.get("window_min"), 15))),
    }


def checkin_times(checkins: dict[str, Any]) -> list[str]:
    """"10:00" to "18:00" every 4 hours -> ["10:00", "14:00", "18:00"]."""
    def minutes(hhmm):
        try:
            h, m = (int(x) for x in str(hhmm).split(":")[:2])
            return h * 60 + m
        except ValueError:
            return None

    start, end = minutes(checkins.get("start")), minutes(checkins.get("end"))
    step = int(_num(checkins.get("every_hours"), 4)) * 60
    if start is None or end is None or step <= 0 or end < start:
        return []
    return [f"{t // 60:02d}:{t % 60:02d}" for t in range(start, end + 1, step)]


def _muster(value) -> dict[str, Any]:
    m = dict(value or {})
    m["pickups"] = _with_ids(m.get("pickups"))
    m["checkins"] = _checkins(m.get("checkins"))
    if "reach_999" in m:  # renamed in 1.4
        m.setdefault("reach_emergency", m.pop("reach_999"))
    for key in ("contact", "signal_rules", "do_not", "reach_emergency"):
        m[key] = _text_list(m.get(key))
    for key in ("stay_put", "wait", "note_spot", "message_format", "relay_id"):
        m[key] = (m.get(key) or "").strip() if isinstance(m.get(key), str) else (m.get(key) or "")
    return m


def _plans(value) -> list[dict[str, Any]]:
    plans = _with_ids(value)
    for plan in plans:
        plan["title"] = (plan.get("title") or "").strip() or "Untitled plan"
        plan["steps"] = _with_ids(plan.get("steps"))
        for step in plan["steps"]:
            step["fallbacks"] = _text_list(step.get("fallbacks"))
            step["after_hours"] = _after_hours(step.get("after_hours"))
        plan["do_not"] = _text_list(plan.get("do_not"))
    return plans


def _after_hours(value) -> float | None:
    """Hours after the outage started when a step falls due; None means from the start."""
    if value in (None, ""):
        return None
    hours = _num(value, None)
    return max(0.0, float(hours)) if hours is not None else None


def step_schedule(plan: dict[str, Any] | None, elapsed_hours: float, done: list[str]) -> dict[str, Any]:
    """Which timed steps of a plan are due now and which comes next.

    Only steps with after_hours > 0 count: the rest are for straight away.
    """
    timed = sorted((s for s in (plan or {}).get("steps", []) if (s.get("after_hours") or 0) > 0),
                   key=lambda s: s["after_hours"])
    due = [s for s in timed if s["after_hours"] <= elapsed_hours and s.get("id") not in done]
    upcoming = [s for s in timed if s["after_hours"] > elapsed_hours]
    return {"due": due, "next": upcoming[0] if upcoming else None}


def hours_label(hours: float | None) -> str:
    if not hours:
        return ""
    return f"{hours / 24:g} days" if hours >= 48 and hours % 24 == 0 else f"{hours:g} h"


def plan_save(state, data, today):
    plan = state["plan"]
    if "household_name" in data:
        plan["household_name"] = (data["household_name"] or "").strip()
    if "home" in data:
        home = data["home"] or {}
        plan["home"] = {"address": (home.get("address") or "").strip(), "notes": (home.get("notes") or "").strip()}
    for key in PLAN_LISTS:
        if key in data:
            plan[key] = _with_ids(data[key])
    for row in plan.get("circle", []):
        row["roles"] = [r for r in row.get("roles") or [] if r]
    if "muster" in data:
        plan["muster"] = _muster(data["muster"])
    if "plans" in data:
        plan["plans"] = _plans(data["plans"])
    if "notes" in data:
        plan["notes"] = data["notes"] or ""
    if "radio" in data:
        plan["radio"] = (data["radio"] or "").strip()


def who_label(who: str | None, state: dict[str, Any]) -> str:
    """ "at_home" -> "Whoever is at home", "has:<id>" -> "Whoever has Peter", "person:<id>" -> "Grandma"."""
    fixed = {"everyone": "Everyone", "at_home": "Whoever is at home", "away": "Whoever is away from home"}
    who = who or "everyone"
    if who in fixed:
        return fixed[who]
    kind, _, ref = who.partition(":")
    household = state.get("household", {})
    people = household.get("people", []) + household.get("pets", []) + state.get("plan", {}).get("circle", [])
    name = next((p.get("name") for p in people if p.get("id") == ref), None) or "someone"
    return f"Whoever has {name}" if kind == "has" else name


def plan_summary(state: dict[str, Any], plan: dict[str, Any] | None) -> list[str]:
    """Short lines for a phone notification: the plan's steps, the meeting order and check-in times."""
    lines = []
    if plan:
        for step in plan.get("steps", [])[:6]:
            after = f"[after {hours_label(step.get('after_hours'))}] " if step.get("after_hours") else ""
            line = f"• {after}{who_label(step.get('who'), state)}: {step.get('do', '')}"
            if step.get("where"):
                line += f" ({step['where']})"
            if step.get("fallbacks"):
                line += f". If not: {' / '.join(step['fallbacks'])}"
            lines.append(line)
        lines += [f"✗ {rule}" for rule in plan.get("do_not", [])[:2]]
    places = [p for p in state.get("plan", {}).get("places", []) if p.get("kind") in ("home", "rally") and p.get("name")]
    if places:
        lines.append("Meet: " + " → ".join(p["name"] for p in places))
    times = checkin_times(state.get("plan", {}).get("muster", {}).get("checkins", {}))
    if times:
        lines.append("Check-ins: " + " · ".join(times))
    return lines


def upgrade_state(data: dict[str, Any], major: int, minor: int, defaults: dict[str, Any],
                  plan_templates: dict[str, Any]) -> dict[str, Any]:
    """Numbered upgrades for the stored data, run by Home Assistant's Store when versions differ.

    Each step takes the data from one version to the next. A newer minor
    version (written by a newer Readiness) is compatible by definition, so it
    is kept as it is; a newer major version never gets here, because Home
    Assistant refuses to load it.
    """
    if major == 1 and minor < 2:
        # 1.1 -> 1.2: the first format was filled in at every start-up. Do that one last
        # time: anything added since (barcodes, car readings, the household plan).
        data = {**defaults, **data}
        data["household"] = {**defaults["household"], **data.get("household", {})}
        seeded = bool((data.get("plan") or {}).get("seeded"))
        data["plan"] = migrate_plan(data.get("plan"), plan_templates)
        if not seeded and plan_templates.get("region"):
            data["plan"]["region"] = plan_templates["region"]
    if major == 1 and minor < 3:
        # 1.2 -> 1.3: region packs. Everything stored so far was filled in with the UK
        # defaults, and "How we reach 999" became "How we reach the emergency number".
        plan = data.get("plan")
        if isinstance(plan, dict):
            plan.setdefault("region", "GB")
            muster = plan.get("muster")
            if isinstance(muster, dict) and "reach_999" in muster:
                muster.setdefault("reach_emergency", muster.pop("reach_999"))
    return data


def migrate_plan(plan: dict[str, Any], templates: dict[str, Any]) -> dict[str, Any]:
    """Bring a stored plan up to the current shape.

    Old contacts become numbers, old meeting points become places, and the
    region's numbers and default muster wording are seeded once (so deleting them
    later sticks).
    """
    plan = copy.deepcopy(plan or {})
    plan.setdefault("household_name", "")
    plan.setdefault("home", {"address": "", "notes": ""})
    for key in PLAN_LISTS + ("plans",):
        plan.setdefault(key, [])
    plan.setdefault("notes", "")

    for contact in plan.pop("contacts", None) or []:
        label = " ".join(x for x in (contact.get("name"), f"({contact['role']})" if contact.get("role") else "") if x)
        plan["numbers"].append({"id": contact.get("id") or new_id(), "label": label, "phone": contact.get("phone", ""),
                                "address": "", "notes": ""})
    for point in plan.pop("meeting_points", None) or []:
        plan["places"].append({"id": point.get("id") or new_id(), "name": point.get("name", ""), "kind": "rally",
                               "address": "", "notes": point.get("note", ""), "person_id": None})

    if not plan.get("seeded"):
        plan["numbers"] = [
            {"id": new_id(), "address": "", "notes": "", **number} for number in templates.get("numbers", [])
        ] + plan["numbers"]
        if not any(p.get("kind") == "home" for p in plan["places"]):
            plan["places"].insert(0, {"id": new_id(), "name": "Home", "kind": "home", "address": "", "notes": "",
                                      "person_id": None, "move_on": ""})
        plan["seeded"] = True
    if "radio" not in plan:
        plan["radio"] = templates.get("radio", "")
    if "muster" not in plan:
        defaults = templates.get("muster", {})
        plan["muster"] = _muster({**defaults, "pickups": [], "relay_id": ""})
    plan["muster"] = _muster(plan["muster"])
    plan["plans"] = _plans(plan["plans"])
    return plan


def _plan_ref(state, ref):
    """A plan by id or (case-insensitive) title."""
    if not ref:
        return None
    ref_l = str(ref).strip().lower()
    return next((p for p in state["plan"].get("plans", []) if p["id"] == ref or p.get("title", "").lower() == ref_l), None)


def outage_start(state, data, now_iso):
    outage = state["outage"]
    plan = _plan_ref(state, data.get("plan_id"))
    if data.get("plan_id") and plan is None:
        raise OpError(f"No plan called {data['plan_id']}")
    if outage.get("active"):
        if plan:
            outage["plan_id"] = plan["id"]
        return
    text = data.get("note") or "Outage mode started" + (f": {plan['title']}" if plan else "")
    state["outage"] = {"active": True, "started": now_iso, "ended": None, "plan_id": plan["id"] if plan else None,
                       "done": [], "log": [{"at": now_iso, "text": text}]}


def outage_plan(state, data, today):
    """Switch the active plan during an outage."""
    plan = _plan_ref(state, data.get("plan_id"))
    state["outage"]["plan_id"] = plan["id"] if plan else None
    state["outage"]["done"] = []


def outage_step(state, data, today):
    """Tick a step of the active plan on or off."""
    done = state["outage"].setdefault("done", [])
    step = data.get("step_id")
    if data.get("done", step not in done):
        if step not in done:
            done.append(step)
    elif step in done:
        done.remove(step)


def outage_end(state, data, now_iso):
    outage = state["outage"]
    if not outage.get("active"):
        return
    outage["active"] = False
    outage["ended"] = now_iso
    outage["log"].append({"at": now_iso, "text": data.get("note") or "Outage mode ended"})


def outage_log(state, data, now_iso):
    if not data.get("text"):
        raise OpError("Log entry needs text")
    state["outage"].setdefault("log", []).append({"at": now_iso, "text": data["text"]})


def shopping_add(state, data, today):
    if not data.get("summary"):
        raise OpError("Shopping item needs a summary")
    row = {"id": new_id(), "summary": data["summary"], "status": "needs_action", "description": data.get("description")}
    state["shopping"].append(row)
    return {"id": row["id"]}


def shopping_update(state, data, today):
    """Manual items live in state['shopping']; generated ones are 'bought' markers."""
    uid = data["id"]
    if uid.startswith("auto:"):
        key = uid[5:]
        if data.get("status") == "completed":
            state["shopping_bought"][key] = today.isoformat()
        elif data.get("status") == "needs_action":
            state["shopping_bought"].pop(key, None)
        return
    row = _find(state["shopping"], uid, "shopping item")
    for key in ("summary", "status", "description"):
        if key in data:
            row[key] = data[key]


def shopping_delete(state, data, today):
    ids = set(data.get("ids") or [])
    state["shopping"] = [s for s in state["shopping"] if s["id"] not in ids]
    for uid in ids:
        if uid.startswith("auto:"):
            # A deleted generated item is just "done for now" - it reappears if still short.
            state["shopping_bought"][uid[5:]] = today.isoformat()


def snooze(state, data, today):
    days = int(_num(data.get("days"), 7))
    state["snoozed"][data["key"]] = (today + timedelta(days=days)).isoformat()


# Ops that take `now_iso` instead of `today`
TIMESTAMP_OPS = {"outage.start", "outage.end", "outage.log"}

OPS: dict[str, Callable[..., Any]] = {
    "household.update": household_update,
    "item.save": item_save,
    "item.delete": item_delete,
    "item.adjust": item_adjust,
    "item.check": item_check,
    "kit.create": kit_create,
    "kit.save": kit_save,
    "kit.delete": kit_delete,
    "kit.item": kit_item,
    "kit.item_delete": kit_item_delete,
    "kit.check": kit_check,
    "task.save": task_save,
    "task.delete": task_delete,
    "task.complete": task_complete,
    "task.snooze": task_snooze,
    "plan.save": plan_save,
    "outage.start": outage_start,
    "outage.end": outage_end,
    "outage.log": outage_log,
    "outage.plan": outage_plan,
    "outage.step": outage_step,
    "shopping.add": shopping_add,
    "shopping.update": shopping_update,
    "shopping.delete": shopping_delete,
    "snooze": snooze,
    "barcode.scan": barcode_scan,
    "barcode.assign": barcode_assign,
    "barcode.forget": barcode_forget,
    "barcode.unscan": barcode_unscan,
    "barcode.lookup_result": barcode_lookup_result,
    "barcode.retry": barcode_retry,
}

# Ops that need the generic foods table
GENERIC_OPS = {"barcode.scan", "barcode.assign", "barcode.unscan"}


def apply(state: dict[str, Any], op: str, data: dict[str, Any], today: date, now_iso: str,
          kit_data: dict[str, Any], generic_foods: dict[str, Any] | None = None) -> tuple[dict[str, Any], Any]:
    """Apply an op to a deep copy of state; the caller swaps it in only on success."""
    fn = OPS.get(op)
    if fn is None:
        raise OpError(f"Unknown op: {op}")
    new_state = copy.deepcopy(state)
    if op in TIMESTAMP_OPS:
        result = fn(new_state, data, now_iso)
    elif op == "kit.create":
        result = fn(new_state, data, today, kit_data)
    elif op in GENERIC_OPS:
        result = fn(new_state, data, today, generic_foods or {})
    else:
        result = fn(new_state, data, today)
    return new_state, result
