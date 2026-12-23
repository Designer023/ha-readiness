"""Region packs: emergency numbers, wording, currency and guidance per country.

Pure Python with no Home Assistant imports, so it can be unit tested on its
own. A pack lives in data/regions/<CODE>.json and is laid over the base
plan_templates.json:

- top-level template keys in the pack (numbers, sources, number_suggestions)
  replace the base ones;
- keys under "muster" replace the base muster keys one by one;
- "plans" replace base plan templates with the same key and add new ones,
  and "omit_plans" drops base ones that don't apply there;
- "vars" fill the {emergency}, {non_urgent} and {report_power_cut}
  placeholders in every template string. Other placeholders, such as {child},
  are left for the panel.

Templates are copied into the stored plan once, so switching region later
only replaces what still matches the old region's defaults (switch_plan).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

FALLBACK = "GB"  # what every install used before region packs existed
TEMPLATE_KEYS = ("numbers", "sources", "number_suggestions", "radio")
MUSTER_TEXT = ("stay_put", "wait", "message_format")
MUSTER_LISTS = ("contact", "signal_rules", "do_not", "reach_emergency")
CURRENCY_SYMBOLS = {
    "EUR": "€", "GBP": "£", "USD": "$", "SEK": "kr", "NOK": "kr", "DKK": "kr", "ISK": "kr",
    "CHF": "CHF", "PLN": "zł", "CZK": "Kč", "HUF": "Ft", "RON": "lei", "BGN": "лв",
    "CAD": "$", "AUD": "$", "NZD": "$", "BRL": "R$", "JPY": "¥",
}


def load_packs(folder: Path) -> dict[str, dict[str, Any]]:
    """Every pack in data/regions, keyed by its code."""
    packs = {}
    for path in sorted(folder.glob("*.json")):
        pack = json.loads(path.read_text(encoding="utf-8"))
        packs[pack["code"]] = pack
    return packs


def pack_for_country(packs: dict[str, dict[str, Any]], country: str | None) -> str:
    """The pack for a Home Assistant country code: its own, else one that lists it, else the fallback."""
    country = (country or "").upper()
    if country in packs:
        return country
    for code, pack in packs.items():
        if country in pack.get("countries", []):
            return code
    return FALLBACK


def resolve(packs: dict[str, dict[str, Any]], chosen: str | None, stored: str | None, country: str | None) -> str:
    """Which region applies.

    1. The region chosen under Configure, if it's a known pack ("auto" means none was chosen).
    2. The region the stored plan was filled in with, so an existing install never changes by itself.
    3. A new install: the pack for Home Assistant's country.
    """
    if chosen and chosen != "auto" and chosen in packs:
        return chosen
    if stored and stored in packs:
        return stored
    return pack_for_country(packs, country)


def currency_symbol(code: str | None) -> str:
    code = (code or "").upper()
    return CURRENCY_SYMBOLS.get(code, code)


def _fill(value: Any, variables: dict[str, str]) -> Any:
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: variables.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_fill(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, variables) for k, v in value.items()}
    return value


def render(base: dict[str, Any], pack: dict[str, Any]) -> dict[str, Any]:
    """The plan templates for one region: base, the pack laid over it, placeholders filled."""
    out = copy.deepcopy(base)
    for key in TEMPLATE_KEYS:
        if key in pack:
            out[key] = copy.deepcopy(pack[key])
    out["muster"] = {**out.get("muster", {}), **copy.deepcopy(pack.get("muster", {}))}
    # Plans: the pack's replace base plans with the same key and add new ones; "omit_plans" drops base ones
    omit = set(pack.get("omit_plans", []))
    own = {p["key"]: p for p in pack.get("plans", [])}
    plans = [copy.deepcopy(own.pop(p["key"], p)) for p in out.get("plans", []) if p["key"] not in omit]
    out["plans"] = plans + [copy.deepcopy(p) for p in pack.get("plans", []) if p["key"] in own]
    out = _fill(out, pack.get("vars", {}))
    out["region"] = pack["code"]
    return out


def apply_currency(profiles: dict[str, Any], catalogue: dict[str, Any], pack: dict[str, Any],
                   ha_currency: str | None) -> str:
    """Put the region's currency on the cash target and the cash preset. Returns the symbol used.

    Home Assistant's own currency wins (Settings > System > General); the pack's is the fallback.
    """
    symbol = currency_symbol(ha_currency or pack.get("currency"))
    for req in profiles.get("base", []):
        if req.get("category") == "cash":
            req["unit"] = symbol
            if pack.get("cash_per_person") is not None:
                req["qty"] = pack["cash_per_person"]
    for preset in catalogue.get("presets", []):
        if preset.get("category") == "cash":
            preset["unit"] = symbol
            preset["name"] = f"Cash ({symbol})"
    return symbol


def summary(pack: dict[str, Any], symbol: str) -> dict[str, Any]:
    """What the panel needs to word things for this region."""
    variables = pack.get("vars", {})
    return {
        "code": pack["code"],
        "name": pack.get("name", pack["code"]),
        "emergency": variables.get("emergency", "112"),
        "currency_symbol": symbol,
    }


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a.get("label", "").strip(), a.get("phone", "").strip()) == (b.get("label", "").strip(), b.get("phone", "").strip())


def switch_plan(plan: dict[str, Any], old: dict[str, Any], new: dict[str, Any], new_id) -> tuple[dict[str, Any], dict[str, Any]]:
    """Move a stored plan from one region's defaults to another's.

    Only what still matches the old region's defaults is replaced: numbers you
    added or edited, and muster wording you changed, are kept as they are.
    Returns the new plan and a report of what changed.
    """
    plan = copy.deepcopy(plan)
    report: dict[str, Any] = {"from": old.get("region"), "to": new.get("region"),
                              "removed": [], "added": [], "kept": [], "muster": []}
    old_numbers = old.get("numbers", [])
    kept = []
    for number in plan.get("numbers", []):
        if any(_same(number, o) for o in old_numbers):
            report["removed"].append(number.get("label", ""))
        else:
            kept.append(number)
            report["kept"].append(number.get("label", ""))
    added = []
    for number in new.get("numbers", []):
        if not any(_same(number, k) for k in kept):
            added.append({"id": new_id(), "address": "", "notes": "", **number})
            report["added"].append(number.get("label", ""))
    plan["numbers"] = added + kept

    muster = plan.setdefault("muster", {})
    old_m, new_m = old.get("muster", {}), new.get("muster", {})
    for key in MUSTER_TEXT + MUSTER_LISTS:
        if key in new_m and muster.get(key) == old_m.get(key) and old_m.get(key) != new_m.get(key):
            muster[key] = copy.deepcopy(new_m[key])
            report["muster"].append(key)
    if plan.get("radio", "") == old.get("radio", "") and new.get("radio") is not None:
        plan["radio"] = new["radio"]
    plan["region"] = new.get("region")
    return plan, report
