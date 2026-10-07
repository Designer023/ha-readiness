"""Readiness target engine.

Pure Python with no Home Assistant imports, so it can be unit tested on its
own. It takes the stored household/stock/kit state plus the guidance profiles
(data/profiles.json) and works out, for the configured N-day target:

* each requirement's need, what's in stock, days covered and shortfall
* per-category roll-ups and the overall "days covered" - the weakest
  critical day-based requirement, i.e. how long the household actually lasts
* expiring/expired batches, kit readiness, due checks/tasks, medicine reorders
* a shopping list that closes every shortfall
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from .barcode import bucket_view

STRICTEST = "strictest"
DAY_BASED = ("person_day", "household_day", "pet_day")
CRITICAL_WEIGHT = 3
# Requirements split between individual consumers, honouring "who eats this"
# (and, for power, which loads each source's sockets can run)
ALLOCATED = ("kcal", "water_l", "pet_food_g", "power_wh")
# Above this many consumers the subset search is skipped and stock treated as shared
MAX_ALLOC_CONSUMERS = 12

# Cars: the sockets only work with the car switched on, and it draws ~200-300 W
# itself, so little of the battery reaches devices over USB/12 V. V2L loses less.
DEFAULT_RESERVE_PCT = 30
DEFAULT_USB_EFFICIENCY_PCT = 10
DEFAULT_V2L_EFFICIENCY_PCT = 70

CATEGORIES = {
    "water": {"label": "Water", "icon": "mdi:water"},
    "food": {"label": "Food", "icon": "mdi:food-variant"},
    "pet": {"label": "Pets", "icon": "mdi:paw"},
    "meds": {"label": "Medicines", "icon": "mdi:pill"},
    "heat": {"label": "Heat", "icon": "mdi:fire"},
    "power": {"label": "Power", "icon": "mdi:battery-charging-high"},
    "cooking": {"label": "Cooking", "icon": "mdi:stove"},
    "light": {"label": "Light", "icon": "mdi:flashlight"},
    "comms": {"label": "Radio & comms", "icon": "mdi:radio"},
    "first_aid": {"label": "First aid", "icon": "mdi:medical-bag"},
    "hygiene": {"label": "Hygiene", "icon": "mdi:hand-wash"},
    "cash": {"label": "Cash", "icon": "mdi:cash"},
    "docs": {"label": "Documents", "icon": "mdi:file-document-multiple"},
    "tools": {"label": "Tools", "icon": "mdi:toolbox"},
}


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _status(ratio: float) -> str:
    if ratio >= 1:
        return "ok"
    if ratio >= 0.5:
        return "warn"
    return "bad"


def _round(value: float | None, places: int = 1) -> float | None:
    if value is None or math.isinf(value):
        return None
    return round(value, places)


# --------------------------------------------------------------------------- profiles


def list_profiles(profiles_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Profiles for a picker: strictest first, then each authority."""
    out = [{"id": STRICTEST, "name": "Strictest of all", "days": max(p["days"] for p in profiles_data["profiles"])}]
    out += [{"id": p["id"], "name": p["name"], "days": p["days"]} for p in profiles_data["profiles"]]
    return out


def resolve_requirements(profiles_data: dict[str, Any], profile_id: str) -> dict[str, Any]:
    """Merge base requirements with one profile (or all, taking the max per key)."""
    profiles = profiles_data["profiles"]
    chosen = profiles if profile_id == STRICTEST else [p for p in profiles if p["id"] == profile_id]
    if not chosen:
        chosen = profiles

    reqs: dict[str, dict[str, Any]] = {r["key"]: {**r, "sources": []} for r in profiles_data["base"]}
    overridden: dict[str, float] = {}
    for profile in chosen:
        for key, override in profile.get("overrides", {}).items():
            if key in reqs and override.get("qty") is not None:
                qty = override["qty"]
                if key not in overridden or qty > overridden[key]:
                    overridden[key] = qty
                    reqs[key]["qty"] = qty
                    reqs[key]["sources"] = [profile["id"]]
                elif qty == overridden[key]:
                    reqs[key]["sources"].append(profile["id"])
        for extra in profile.get("extra", []):
            existing = reqs.get(extra["key"])
            if existing is None:
                reqs[extra["key"]] = {**extra, "sources": [profile["id"]]}
            else:
                if (extra.get("qty") or 0) > (existing.get("qty") or 0):
                    existing["qty"] = extra["qty"]
                existing["sources"].append(profile["id"])

    return {
        "requirements": list(reqs.values()),
        "recommended_days": max(p["days"] for p in chosen),
        "sources": [
            {"profile": p["id"], "name": p["name"], "authority": p.get("authority"), **s}
            for p in chosen
            for s in p.get("sources", [])
        ],
    }


# --------------------------------------------------------------------------- stock


def batch_usable(batch: dict[str, Any], today: date) -> bool:
    expires = parse_date(batch.get("expires"))
    return expires is None or expires >= today


def item_quantity(item: dict[str, Any], today: date) -> float:
    """Usable (non-expired) quantity of an item across its batches."""
    return sum(float(b.get("qty") or 0) for b in item.get("batches", []) if batch_usable(b, today))


def batch_per(item: dict[str, Any], batch: dict[str, Any], key: str) -> float:
    """What one unit of a batch provides.

    Batches from scanned products carry their own per-pack values (a 220 g
    precooked pouch and a 1 kg bag of dry rice are both "Rice"); anything a
    batch doesn't set falls back to the item, so item-level links such as a
    must-have still count.
    """
    own = batch.get("provides") or {}
    value = own[key] if key in own else (item.get("provides") or {}).get(key)
    return float(value or 0)


def stock_totals(items: list[dict[str, Any]], today: date) -> dict[str, float]:
    """Sum of every 'provides' key across usable stock."""
    totals: dict[str, float] = {}
    for item in items:
        for batch in item.get("batches", []):
            qty = float(batch.get("qty") or 0)
            if qty <= 0 or not batch_usable(batch, today):
                continue
            for key in set(item.get("provides") or {}) | set(batch.get("provides") or {}):
                totals[key] = totals.get(key, 0.0) + qty * batch_per(item, batch, key)
    return totals


# --------------------------------------------------------------------------- needs


def _pet_water(pet: dict[str, Any], species: dict[str, Any]) -> float:
    if pet.get("water_l_per_day"):
        return float(pet["water_l_per_day"])
    spec = species.get(pet.get("species"), species["other"])
    return float(pet.get("weight_kg") or 0) * spec["water_l_per_kg_day"]


def _pet_food(pet: dict[str, Any], species: dict[str, Any]) -> float:
    if pet.get("food_g_per_day"):
        return float(pet["food_g_per_day"])
    spec = species.get(pet.get("species"), species["other"])
    return float(pet.get("weight_kg") or 0) * spec["food_g_per_kg_day"]


def _consumer(owner: dict[str, Any], kind: str, index: int, need: float, selective: bool = False) -> dict[str, Any]:
    return {
        "id": owner.get("id") or f"{kind}{index}",
        "name": owner.get("name") or kind.title(),
        "kind": kind,
        "need": float(need),
        "selective": selective,
    }


def consumers_for(req: dict[str, Any], household: dict[str, Any], profiles_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Who shares an allocated requirement, each with their own daily need.

    Food, water and pet food are split between people and pets. Power is split
    between loads: everyone's phones and radio (fine on USB/12 V) and each
    essential device, which needs a mains socket unless marked otherwise.
    """
    people = household.get("people", [])
    pets = household.get("pets", [])
    species = profiles_data["pet_species"]
    key = req["key"]
    out: list[dict[str, Any]] = []
    if key == "kcal":
        bands = profiles_data["age_bands"]
        for i, p in enumerate(people):
            kcal = p.get("kcal") or bands.get(p.get("age_band"), bands["adult"])["kcal"]
            out.append(_consumer(p, "person", i, kcal, selective=bool(p.get("selective"))))
    elif key == "water_l":
        qty = float(req.get("qty") or 0)
        for i, p in enumerate(people):
            # Water to make up must-haves (e.g. formula milk) on top of drinking water
            prep = sum(float(s.get("water_l_per_day") or 0) for s in p.get("staples") or [])
            out.append(_consumer(p, "person", i, qty + prep))
        for i, p in enumerate(pets):
            out.append(_consumer(p, "pet", i, _pet_water(p, species)))
    elif key == "pet_food_g":
        for i, p in enumerate(pets):
            out.append(_consumer(p, "pet", i, _pet_food(p, species)))
    elif key == "power_wh":
        qty = float(req.get("qty") or 0)
        if people and qty > 0:
            phones = _consumer({"id": "phones", "name": "Phones & radio"}, "load", 0, qty * len(people))
            out.append({**phones, "needs": "usb"})
        for i, d in enumerate(household.get("devices", [])):
            device = _consumer(d, "load", i, float(d.get("wh_per_day") or 0))
            out.append({**device, "needs": d.get("needs") or "ac"})
    return out


def daily_need(req: dict[str, Any], household: dict[str, Any], profiles_data: dict[str, Any]) -> float:
    """Daily need for a day-based requirement."""
    if req["key"] in ALLOCATED:
        return sum(c["need"] for c in consumers_for(req, household, profiles_data))

    per = req["per"]
    qty = float(req.get("qty") or 0)
    if per == "person_day":
        need = qty * len(household.get("people", []))
    elif per == "pet_day":
        need = qty * len(household.get("pets", []))
    else:
        need = qty

    return need


def fixed_need(req: dict[str, Any], household: dict[str, Any]) -> float:
    qty = float(req.get("qty") or 0)
    if req["per"] == "person":
        return qty * len(household.get("people", []))
    if req["per"] == "pet":
        return qty * len(household.get("pets", []))
    return qty


# --------------------------------------------------------------------------- who eats what


def eligible(consumer: dict[str, Any], item: dict[str, Any]) -> bool:
    """Can this person/pet use this item?

    `only_for` makes an item exclusive (e.g. a child's milk). Otherwise
    `not_for` excludes people (e.g. no tuna for him). A selective eater only
    counts items that list them in `also_for`, so they don't have to be
    excluded from every tin one by one.
    """
    only = item.get("only_for") or []
    if only:
        return consumer["id"] in only
    if consumer["id"] in (item.get("not_for") or []):
        return False
    if consumer["kind"] == "load":
        # USB/12 V sources (power banks, car sockets) can't run mains appliances
        return consumer.get("needs") == "usb" or (item.get("output") or "usb") == "ac"
    if consumer.get("selective"):
        return consumer["id"] in (item.get("also_for") or [])
    return True


def _bits(mask: int) -> int:
    return bin(mask).count("1")


def allocate(needs: list[float], pools: dict[int, float], max_consumers: int = MAX_ALLOC_CONSUMERS) -> list[dict[str, Any]]:
    """Split stock fairly between consumers who can't all use the same items.

    `needs[i]` is consumer i's daily need. `pools` maps an eligibility bitmask
    (bit i set = consumer i can use it) to the amount in stock. Returns levels
    in ascending order of days, [{"members": mask, "days": d, "pools": [masks]}]:
    everyone in a level lasts exactly `d` days, using up that level's pools.

    Each level is the group S with the lowest (stock any of S can use) /
    (S's combined daily need) - Hall's condition, so the first level is exactly
    how long the whole household lasts. Repeating on the rest gives everyone
    else the most days possible without taking from anyone worse off.
    """
    remaining = [i for i, n in enumerate(needs) if n > 0]
    pools = {m: a for m, a in pools.items() if a > 0}
    levels: list[dict[str, Any]] = []
    while remaining:
        rem_mask = 0
        for i in remaining:
            rem_mask |= 1 << i
        live = {m: a for m, a in pools.items() if m & rem_mask}
        if len(remaining) > max_consumers or all(m & rem_mask == rem_mask for m in live):
            # Everything left is shared by everyone left (the usual case): one level
            need = sum(needs[i] for i in remaining)
            levels.append({"members": rem_mask, "days": sum(live.values()) / need, "pools": list(live)})
            break

        best_days, best_mask = math.inf, 0
        k = len(remaining)
        for sub in range(1, 1 << k):
            mask, need = 0, 0.0
            for j in range(k):
                if sub >> j & 1:
                    mask |= 1 << remaining[j]
                    need += needs[remaining[j]]
            days = sum(a for m, a in live.items() if m & mask) / need
            tol = 1e-9 * max(1.0, days)
            # Ties go to the larger group - the union of all bottleneck groups
            if days < best_days - tol or (abs(days - best_days) <= tol and _bits(mask) > _bits(best_mask)):
                best_days, best_mask = days, mask

        used = [m for m in live if m & best_mask]
        levels.append({"members": best_mask, "days": best_days, "pools": used})
        for m in used:
            del pools[m]
        remaining = [i for i in remaining if not best_mask >> i & 1]
    return levels


def _names(names: list[str]) -> str:
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} & {names[-1]}"


def _entries(items: list[dict[str, Any]], key: str, consumers: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """Every item that counts towards `key`, with who can use it and how much is usable now."""
    out = []
    for item in items:
        batches = item.get("batches", [])
        per = float((item.get("provides") or {}).get(key) or 0) or max((batch_per(item, b, key) for b in batches), default=0)
        if per <= 0:
            continue
        mask = 0
        for i, consumer in enumerate(consumers):
            if eligible(consumer, item):
                mask |= 1 << i
        amount = sum(
            float(b.get("qty") or 0) * batch_per(item, b, key)
            for b in batches
            if float(b.get("qty") or 0) > 0 and batch_usable(b, today)
        )
        out.append({"item": item, "mask": mask, "per": per, "amount": amount})
    return out


def _suggest(key: str, amount: float, entries: list[dict[str, Any]], group: int | None,
             catalogue: dict[str, Any] | None, consumers: list[dict[str, Any]] = ()):
    """(count, name, stock item id or None) of something to buy to cover `amount`.

    Prefers what you already stock that the whole group can use - items
    reserved for that group first, then the one you hold most of - and falls
    back to the first catalogue preset the whole group can use. None if
    there's nothing to suggest.
    """
    candidates = [e for e in entries if not e["item"].get("vehicle") and (group is None or e["mask"] & group == group)]
    if candidates:
        best = min(candidates, key=lambda e: (_bits(e["mask"] & ~group) if group is not None else 0, -e["amount"], -e["per"]))
        return math.ceil(amount / best["per"] - 1e-9), best["item"]["name"], best["item"].get("id")
    for preset in (catalogue or {}).get("presets", []):
        per = float((preset.get("provides") or {}).get(key) or 0)
        if per <= 0:
            continue
        if group is not None:
            mask = 0
            for i, consumer in enumerate(consumers):
                if eligible(consumer, preset):
                    mask |= 1 << i
            if mask & group != group:
                continue
        return math.ceil(amount / per - 1e-9), preset["name"], None
    return None


# --------------------------------------------------------------------------- vehicles


def vehicle_energy(vehicle: dict[str, Any]) -> dict[str, Any]:
    """What a car's battery can give the household without eating its driving reserve.

    `level` is the battery % (resolved from its sensor by the coordinator).
    Only the charge above `reserve_pct` counts, reduced by the efficiency of
    the output: USB/12 V sockets (the car has to be on, so it mostly powers
    itself) or V2L, which can also run mains appliances.
    """
    v2l = bool(vehicle.get("v2l"))
    level = vehicle.get("level")
    reserve = vehicle.get("reserve_pct")
    reserve = float(DEFAULT_RESERVE_PCT if reserve is None or reserve == "" else reserve)
    efficiency = float(vehicle.get("efficiency_pct") or (DEFAULT_V2L_EFFICIENCY_PCT if v2l else DEFAULT_USB_EFFICIENCY_PCT))
    spare_pct = max(0.0, float(level) - reserve) if level is not None else 0.0
    spare_kwh = float(vehicle.get("capacity_kwh") or 0) * spare_pct / 100
    return {
        "output": "ac" if v2l else "usb",
        "reserve_pct": reserve,
        "efficiency_pct": efficiency,
        "spare_pct": spare_pct,
        "spare_kwh": spare_kwh,
        "to_devices_wh": spare_kwh * 1000 * efficiency / 100,
    }


def _vehicle_items(household: dict[str, Any]) -> list[dict[str, Any]]:
    """Cars as stock that only counts towards power (never suggested for buying)."""
    items = []
    for i, vehicle in enumerate(household.get("vehicles", [])):
        energy = vehicle_energy(vehicle)
        items.append({
            "id": f"vehicle:{vehicle.get('id') or i}",
            "name": vehicle.get("name") or "Car",
            "vehicle": True,
            "output": energy["output"],
            "provides": {"power_wh": 1.0},
            "batches": [{"id": "battery", "qty": energy["to_devices_wh"], "expires": None}],
        })
    return items


def _vehicle_summary(household: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for vehicle in household.get("vehicles", []):
        energy = vehicle_energy(vehicle)
        out.append({
            "id": vehicle.get("id"),
            "name": vehicle.get("name") or "Car",
            "v2l": bool(vehicle.get("v2l")),
            "level": vehicle.get("level"),
            "level_at": vehicle.get("level_at"),
            "stale": bool(vehicle.get("stale")),
            "range_km": vehicle.get("range_km"),
            "capacity_kwh": vehicle.get("capacity_kwh"),
            "reserve_pct": energy["reserve_pct"],
            "efficiency_pct": energy["efficiency_pct"],
            "spare_pct": _round(energy["spare_pct"]),
            "spare_kwh": _round(energy["spare_kwh"], 2),
            "to_devices_kwh": _round(energy["to_devices_wh"] / 1000, 2),
        })
    return out


def _allocated_row(base, req, household, profiles_data, items, today, target, catalogue):
    """Requirement row for food/water/pet food, split per person or pet."""
    consumers = [c for c in consumers_for(req, household, profiles_data) if c["need"] > 0]
    if not consumers:
        return None
    full = (1 << len(consumers)) - 1
    entries = _entries(items, req["key"], consumers, today)
    pools: dict[int, float] = {}
    for e in entries:
        if e["mask"] and e["amount"] > 0:
            pools[e["mask"]] = pools.get(e["mask"], 0.0) + e["amount"]
    levels = allocate([c["need"] for c in consumers], pools)
    restricted = any(e["mask"] != full for e in entries)

    per_consumer, short_groups = [], []
    for level in levels:
        members = [c for i, c in enumerate(consumers) if level["members"] >> i & 1]
        need = sum(c["need"] for c in members)
        level_entries = [e for e in entries if e["mask"] in level["pools"] and e["amount"] > 0]
        for i, c in enumerate(consumers):
            if not level["members"] >> i & 1:
                continue
            # Only what this consumer can use - a shared level still has items reserved for others
            items_used = [e["item"]["name"] for e in level_entries if e["mask"] >> i & 1]
            per_consumer.append({"id": c["id"], "name": c["name"], "kind": c["kind"], "need": _round(c["need"], 2),
                                 "days": _round(level["days"]), "status": _status(level["days"] / target), "items": items_used})
        short = (target - level["days"]) * need
        if short <= 1e-9:
            continue
        everyone = level["members"] == full
        who = _names([c["name"] for c in members])
        suggestion = _suggest(req["key"], short, entries, level["members"], catalogue, consumers)
        label = req["name"] if everyone else f"{req['name']} for {who}"
        summary = f"{label}: {suggestion[0]} × {suggestion[1]}" if suggestion else f"{label}: {short:,.0f} {req['unit']}"
        short_groups.append({
            "key": f"req:{req['key']}" if everyone else f"req:{req['key']}:{'+'.join(sorted(c['id'] for c in members))}",
            "summary": summary, "names": who, "ids": [c["id"] for c in members], "amount": _round(short, 2),
            "item_id": suggestion[2] if suggestion else None,
        })

    first = levels[0]
    total_need = sum(c["need"] for c in consumers)
    days = first["days"]
    limited = [c["name"] for i, c in enumerate(consumers) if first["members"] >> i & 1]
    return {
        **base,
        "have": _round(sum(pools.values()), 2),  # only stock someone can actually use
        "daily": _round(total_need, 2),
        "required": _round(total_need * target, 2),
        "days": _round(days),
        "ratio": days / target,
        "shortfall": _round(sum(g["amount"] for g in short_groups), 2),
        "restricted": restricted,
        "limited_to": _names(limited) if restricted and first["members"] != full else None,
        "per_consumer": per_consumer if restricted else [],
        "short_groups": short_groups,
    }


def _staple_rows(household: dict[str, Any], totals: dict[str, float], target: int) -> list[dict[str, Any]]:
    """A person's daily must-haves (e.g. a child's milk) as critical day-based requirements."""
    rows = []
    for person in household.get("people", []):
        for staple in person.get("staples") or []:
            per_day = float(staple.get("per_day") or 0)
            if per_day <= 0:
                continue
            staple_id = staple.get("id") or "{}-{}".format(person.get("id"), staple.get("name"))
            key = f"staple:{staple_id}"
            have = totals.get(key, 0.0)
            days = have / per_day
            rows.append({
                "key": key,
                "name": f"{staple.get('name') or 'Must-have'} ({person.get('name', '')})",
                "category": staple.get("category") or "food",
                "critical": True,
                "unit": staple.get("unit") or "serving",
                "per": "person_day",
                "sources": [],
                "active": True,
                "have": _round(have, 2),
                "daily": per_day,
                "required": _round(per_day * target, 2),
                "days": _round(days),
                "ratio": days / target,
                "owner": person.get("name"),
                "owner_id": person.get("id"),
            })
    return rows


# --------------------------------------------------------------------------- evaluate


def evaluate(
    state: dict[str, Any],
    profiles_data: dict[str, Any],
    catalogue: dict[str, Any] | None = None,
    today: date | None = None,
    warn_days: int = 30,
    generic_foods: dict[str, Any] | None = None,
) -> dict[str, Any]:
    today = today or date.today()
    household = state.get("household", {})
    items = state.get("items", [])
    target = max(1, int(household.get("target_days") or 7))
    profile_id = household.get("profile") or STRICTEST
    resolved = resolve_requirements(profiles_data, profile_id)
    totals = stock_totals(items, today)
    vehicle_items = _vehicle_items(household)

    results: list[dict[str, Any]] = []
    for req in resolved["requirements"]:
        months = req.get("months")
        active = not months or today.month in months
        have = totals.get(req["key"], 0.0)
        base = {
            "key": req["key"],
            "name": req["name"],
            "category": req["category"],
            "critical": bool(req.get("critical")),
            "unit": req["unit"],
            "per": req["per"],
            "sources": req.get("sources", []),
            "active": active,
            "have": _round(have, 2),
        }
        if req["key"] in ALLOCATED:
            row = _allocated_row(base, req, household, profiles_data, items + vehicle_items, today, target, catalogue)
            if row:
                results.append(row)
        elif req["per"] in DAY_BASED:
            daily = daily_need(req, household, profiles_data)
            if daily <= 0:
                continue
            required = daily * target
            days = have / daily
            ratio = days / target
            results.append({**base, "daily": _round(daily, 2), "required": _round(required, 2), "days": _round(days), "ratio": ratio})
        else:
            required = fixed_need(req, household)
            if required <= 0:
                continue
            ratio = have / required
            results.append({**base, "daily": None, "required": _round(required, 2), "days": None, "ratio": ratio})

    meds = _evaluate_meds(household, target, today)
    for med in meds:
        results.append(
            {
                "key": f"med:{med['id']}",
                "name": f"{med['name']} ({med['owner']})",
                "category": "meds",
                "critical": True,
                "unit": med["unit"],
                "per": "person_day",
                "sources": [],
                "active": True,
                "have": med["stock"],
                "daily": med["per_day"],
                "required": _round(med["per_day"] * (target + med["lead_days"]), 2),
                "days": med["days"],
                "ratio": med["days"] / target if med["days"] is not None else 1,
            }
        )
    results += _staple_rows(household, totals, target)

    for r in results:
        r["status"] = _status(r["ratio"]) if r["active"] else "off_season"
        if not r["active"]:
            r["shortfall"] = 0
        elif "shortfall" not in r:  # allocated rows work theirs out per group
            r["shortfall"] = _round(max(0.0, (r["required"] or 0) - (r["have"] or 0)), 2)
        r["ratio"] = round(min(r["ratio"], 9.99), 3)

    active = [r for r in results if r["active"]]
    critical = [r for r in active if r["critical"]]
    day_critical = [r for r in critical if r["days"] is not None]

    days_covered = min((r["days"] for r in day_critical), default=None)
    weakest_pool = critical or active
    weakest = min(weakest_pool, key=lambda r: r["ratio"], default=None)
    weights = [(CRITICAL_WEIGHT if r["critical"] else 1) for r in active]
    score = (
        round(100 * sum(min(r["ratio"], 1) * w for r, w in zip(active, weights)) / sum(weights))
        if active
        else 0
    )

    categories = {}
    for cat, meta in CATEGORIES.items():
        rows = [r for r in results if r["category"] == cat]
        if not rows:
            continue
        live = [r for r in rows if r["active"]]
        day_rows = [r["days"] for r in live if r["days"] is not None]
        ratio = min((r["ratio"] for r in live), default=1)
        categories[cat] = {
            **meta,
            "days": min(day_rows) if day_rows else None,
            "ratio": ratio,
            "status": _status(ratio) if live else "off_season",
            "critical": any(r["critical"] for r in live),
            "keys": [r["key"] for r in rows],
        }

    expiring, expired = _expiries(state, today, warn_days, target)
    kits = [_evaluate_kit(kit, today) for kit in state.get("kits", [])]
    checks_due = _checks_due(items, today)
    tasks = _evaluate_tasks(state.get("tasks", []), today)

    return {
        "today": today.isoformat(),
        "target_days": target,
        "profile": profile_id,
        "recommended_days": resolved["recommended_days"],
        "sources": resolved["sources"],
        "days_covered": days_covered,
        "target_met": bool(critical) and all(r["ratio"] >= 1 for r in critical),
        "score": score,
        "weakest": _summary(weakest),
        "requirements": results,
        "categories": categories,
        "meds": meds,
        "expiring": expiring,
        "expired": expired,
        "kits": kits,
        "checks_due": checks_due,
        "tasks": tasks,
        "tasks_due": [t for t in tasks if t["due_in"] is not None and t["due_in"] <= 0],
        "shopping": _shopping(results, kits, meds, items, catalogue, today),
        "vehicles": _vehicle_summary(household),
        "to_sort": bucket_view(state, generic_foods or {}, catalogue),
    }


def _summary(req: dict[str, Any] | None) -> dict[str, Any] | None:
    if req is None:
        return None
    summary = {k: req[k] for k in ("key", "name", "category", "days", "ratio", "shortfall", "unit", "status")}
    summary["limited_to"] = req.get("limited_to")
    return summary


def _evaluate_meds(household: dict[str, Any], target: int, today: date) -> list[dict[str, Any]]:
    out = []
    owners = [(p, "person") for p in household.get("people", [])] + [(p, "pet") for p in household.get("pets", [])]
    for owner, kind in owners:
        for med in owner.get("meds", []) or []:
            per_day = float(med.get("per_day") or 0)
            if per_day <= 0:
                continue
            stock = float(med.get("stock") or 0)
            lead = int(med.get("reorder_lead_days") or 7)
            days = stock / per_day
            reorder_in = math.floor(days - target - lead)
            out.append(
                {
                    "id": med.get("id") or f"{owner.get('id')}-{med.get('name')}",
                    "name": med.get("name", "Medicine"),
                    "owner": owner.get("name", ""),
                    "owner_id": owner.get("id"),
                    "owner_kind": kind,
                    "unit": med.get("unit") or "dose",
                    "per_day": per_day,
                    "stock": stock,
                    "lead_days": lead,
                    "days": round(days, 1),
                    "reorder_on": (today + timedelta(days=max(0, reorder_in))).isoformat(),
                    "reorder_due": reorder_in <= 0,
                }
            )
    return out


def _expiries(state: dict[str, Any], today: date, warn_days: int, target: int):
    expiring, expired = [], []

    def consider(entry: dict[str, Any]) -> None:
        exp = parse_date(entry["expires"])
        if exp is None:
            return
        left = (exp - today).days
        entry["days_left"] = left
        if left < 0:
            expired.append(entry)
        elif left <= warn_days:
            entry["within_target"] = left < target
            expiring.append(entry)

    for item in state.get("items", []):
        for batch in item.get("batches", []):
            if float(batch.get("qty") or 0) > 0:
                consider({"source": "stock", "item_id": item["id"], "batch_id": batch.get("id"),
                          "name": item["name"], "qty": batch.get("qty"), "unit": item.get("unit"),
                          "expires": batch.get("expires")})
    for kit in state.get("kits", []):
        for kit_item in kit.get("items", []):
            if kit_item.get("packed"):
                consider({"source": "kit", "kit_id": kit["id"], "kit": kit["name"], "item_id": kit_item["id"],
                          "name": kit_item["name"], "qty": kit_item.get("qty"), "unit": "",
                          "expires": kit_item.get("expires")})

    expiring.sort(key=lambda e: e["days_left"])
    expired.sort(key=lambda e: e["days_left"])
    return expiring, expired


def kit_item_active(kit_item: dict[str, Any], today: date) -> bool:
    months = kit_item.get("months")
    return not months or today.month in months


def kit_item_qty(kit: dict[str, Any], kit_item: dict[str, Any]) -> int:
    qty = int(kit_item.get("qty") or 1)
    if kit_item.get("per_seat"):
        qty *= int(kit.get("seats") or 1)
    return qty


def _evaluate_kit(kit: dict[str, Any], today: date) -> dict[str, Any]:
    active, missing, expired, seasonal_off = [], [], [], []
    for kit_item in kit.get("items", []):
        if not kit_item_active(kit_item, today):
            seasonal_off.append(kit_item["id"])
            continue
        active.append(kit_item)
        exp = parse_date(kit_item.get("expires"))
        if kit_item.get("packed") and exp is not None and exp < today:
            expired.append({"id": kit_item["id"], "name": kit_item["name"]})
        elif not kit_item.get("packed"):
            missing.append({"id": kit_item["id"], "name": kit_item["name"], "qty": kit_item_qty(kit, kit_item)})
    ready = len(active) - len(missing) - len(expired)
    last = parse_date(kit.get("last_checked"))
    check_days = int(kit.get("check_days") or 90)
    next_check = (last + timedelta(days=check_days)) if last else today
    return {
        "id": kit["id"],
        "name": kit["name"],
        "type": kit.get("type", "custom"),
        "ready_pct": round(100 * ready / len(active)) if active else 100,
        "total": len(active),
        "missing": missing,
        "expired": expired,
        "seasonal_off": seasonal_off,
        "last_checked": kit.get("last_checked"),
        "next_check": next_check.isoformat(),
        "check_due": next_check <= today,
    }


def _checks_due(items: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    out = []
    for item in items:
        check_days = item.get("check_days")
        if not check_days or item_quantity(item, today) <= 0:
            continue
        last = parse_date(item.get("last_checked"))
        due = (last + timedelta(days=int(check_days))) if last else today
        if due <= today:
            out.append({"item_id": item["id"], "name": item["name"], "due": due.isoformat()})
    return out


def _evaluate_tasks(tasks: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    out = []
    for task in tasks:
        due = parse_date(task.get("next_due"))
        out.append({**task, "due_in": (due - today).days if due else None})
    out.sort(key=lambda t: (t["due_in"] is None, t["due_in"] if t["due_in"] is not None else 0))
    return out


def _shopping(results, kits, meds, items, catalogue, today) -> list[dict[str, Any]]:
    out = []
    for r in results:
        if not r["active"] or r["key"].startswith("med:"):
            continue
        base = {"category": r["category"], "critical": r["critical"], "unit": r["unit"]}
        if "short_groups" in r:
            # Food/water/pet food: one line per group that's short
            out += [{**base, "key": g["key"], "summary": g["summary"], "shortfall": g["amount"], "item_id": g["item_id"]}
                    for g in r["short_groups"]]
            continue
        if r["ratio"] >= 1:
            continue
        shortfall = r["shortfall"] or 0
        suggestion = _suggest(r["key"], shortfall, _entries(items, r["key"], [], today), None, catalogue)
        summary = f"{r['name']}: {suggestion[0]} × {suggestion[1]}" if suggestion else f"{r['name']}: {shortfall:g} {r['unit']}"
        out.append({**base, "key": f"req:{r['key']}", "summary": summary, "shortfall": shortfall,
                    "item_id": suggestion[2] if suggestion else None})
    for med in meds:
        if med["reorder_due"]:
            out.append({"key": f"med:{med['id']}", "summary": f"Reorder {med['name']} for {med['owner']}",
                        "category": "meds", "critical": True, "shortfall": None, "unit": med["unit"]})
    for kit in kits:
        for miss in kit["missing"] + kit["expired"]:
            out.append({"key": f"kit:{kit['id']}:{miss['id']}", "summary": f"{kit['name']}: {miss['name']}",
                        "category": "kit", "critical": False, "shortfall": miss.get("qty"), "unit": ""})
    out.sort(key=lambda s: not s["critical"])
    return out
