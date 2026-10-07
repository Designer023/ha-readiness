"""Barcode helpers: product summaries, pack sizes and generic-food suggestions.

Pure Python (no Home Assistant imports), tested alongside the engine. The
network lookup lives in products.py; this module turns an Open Food Facts
product record into what Readiness needs - a short label, the pack size, what
one pack provides (kcal, litres of water or grams of pet food) and which
generic stock item it most likely belongs to ("Ben's Original basmati" is
just Rice).
"""

from __future__ import annotations

import re
from typing import Any

# Fields requested from Open Food Facts (keeps responses small)
OFF_FIELDS = (
    "code,product_name,product_name_en,generic_name,brands,quantity,product_quantity,"
    "product_quantity_unit,categories_tags,nutriments,image_front_small_url"
)

_UNITS = {
    "g": ("g", 1.0), "gr": ("g", 1.0), "gram": ("g", 1.0), "grams": ("g", 1.0), "kg": ("g", 1000.0),
    "mg": ("g", 0.001), "oz": ("g", 28.35), "lb": ("g", 453.6), "lbs": ("g", 453.6),
    "ml": ("ml", 1.0), "cl": ("ml", 10.0), "dl": ("ml", 100.0), "l": ("ml", 1000.0),
    "litre": ("ml", 1000.0), "litres": ("ml", 1000.0), "liter": ("ml", 1000.0), "liters": ("ml", 1000.0),
}
_QUANTITY = re.compile(
    r"(?:(\d+)\s*[x×*]\s*)?(\d+(?:[.,]\d+)?)\s*(kg|grams?|gr|g|mg|ml|cl|dl|litres?|liters?|l|oz|lbs?)(?![a-z])",
    re.IGNORECASE,
)


def normalise_barcode(raw: Any) -> str | None:
    """Digits of an EAN-8/13, UPC-A/E or GTIN-14 barcode, or None."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits if 6 <= len(digits) <= 14 else None


def parse_quantity(text: Any, product_quantity: Any = None, unit: Any = None) -> dict[str, Any] | None:
    """Net pack size as {"amount", "unit": "g" | "ml"}, or None when it can't be told.

    Prefers Open Food Facts' parsed product_quantity; otherwise reads the label
    text ("220 g", "6 x 25 g", "1.5 kg", "500ml"). A bare number such as "250"
    is ambiguous, so it's None.
    """
    if product_quantity not in (None, "") and unit:
        factor = _UNITS.get(str(unit).strip().lower())
        try:
            amount = float(product_quantity)
        except (TypeError, ValueError):
            amount = 0.0
        if factor and amount > 0:
            return {"amount": round(amount * factor[1], 2), "unit": factor[0]}
    match = _QUANTITY.search(str(text or ""))
    if not match:
        return None
    count = int(match.group(1) or 1)
    amount = float(match.group(2).replace(",", "."))
    base, factor = _UNITS[match.group(3).lower()]
    total = count * amount * factor
    return {"amount": round(total, 2), "unit": base} if total > 0 else None


def kcal_per_100(nutriments: dict[str, Any] | None) -> float | None:
    """Energy per 100 g/ml in kcal, converting from kJ when that's all there is."""
    n = nutriments or {}
    for key in ("energy-kcal_100g", "energy-kcal"):
        try:
            if n.get(key) not in (None, ""):
                return float(n[key])
        except (TypeError, ValueError):
            pass
    for key in ("energy-kj_100g", "energy_100g"):
        try:
            if n.get(key) not in (None, ""):
                return round(float(n[key]) / 4.184, 1)
        except (TypeError, ValueError):
            pass
    return None


def summarise(product: dict[str, Any], source: str = "off") -> dict[str, Any]:
    """The parts of an Open Food Facts record Readiness keeps."""
    brands = [b.strip() for b in str(product.get("brands") or "").split(",") if b.strip()]
    return {
        "name": (product.get("product_name_en") or product.get("product_name") or product.get("generic_name") or "").strip(),
        "brand": brands[0] if brands else "",
        "quantity": (product.get("quantity") or "").strip(),
        "net": parse_quantity(product.get("quantity"), product.get("product_quantity"), product.get("product_quantity_unit")),
        "kcal_100": kcal_per_100(product.get("nutriments")),
        "categories": list(product.get("categories_tags") or [])[:60],
        "image": product.get("image_front_small_url"),
        "source": source,
    }


def label_of(product: dict[str, Any] | None) -> str:
    """ "Ben's Original Riz Basmati 220 g" - brand, name and size without repeats."""
    if not product:
        return ""
    brand, name, quantity = product.get("brand", ""), product.get("name", ""), product.get("quantity", "")
    parts = [brand] if brand and brand.lower() not in name.lower() else []
    parts += [name, quantity]
    return " ".join(p for p in parts if p).strip()


def generic_food(generic_foods: dict[str, Any], key: str | None) -> dict[str, Any] | None:
    return next((f for f in generic_foods.get("foods", []) if f["key"] == key), None) if key else None


def match_generic(categories: list[str], generic_foods: dict[str, Any]) -> dict[str, Any] | None:
    """First generic food (most specific first) sharing a category with the product."""
    tags = set(categories or [])
    return next((f for f in generic_foods.get("foods", []) if tags & set(f["match"])), None)


def storage_flags(categories: list[str], generic_foods: dict[str, Any]) -> dict[str, bool]:
    tags = categories or []
    chilled = any(t in generic_foods.get("chilled", []) for t in tags) or any(
        t.startswith(p) for t in tags for p in generic_foods.get("chilled_prefixes", [])
    )
    frozen = any(t.startswith(p) for t in tags for p in generic_foods.get("frozen_prefixes", []))
    return {"chilled": chilled and not frozen, "frozen": frozen}


def suggest(product: dict[str, Any] | None, generic_foods: dict[str, Any]) -> dict[str, Any]:
    """Where a looked-up product most likely goes, and what one pack provides.

    Calories come from the product's own nutrition, because "rice" can be
    precooked (~140 kcal/100 g) or dry (~360). When the pack size is missing
    the generic default size is used and flagged so it can be checked.
    """
    product = product or {}
    food = match_generic(product.get("categories", []), generic_foods) or generic_food(generic_foods, "other_food")
    flags = storage_flags(product.get("categories", []), generic_foods)
    net = product.get("net")
    needs_size = net is None
    amount = net["amount"] if net else float(food.get("default_net") or 0)
    key = food.get("provides", "kcal")

    per_pack: dict[str, float] = {}
    if key == "kcal":
        kcal_100 = product.get("kcal_100")
        if kcal_100 is not None and amount:
            per_pack["kcal"] = round(kcal_100 * amount / 100)
    elif key == "water_l" and amount:
        per_pack["water_l"] = round(amount / 1000, 2)
    elif key == "pet_food_g" and amount:
        per_pack["pet_food_g"] = round(amount)

    return {
        "generic": food["key"],
        "generic_name": food["name"],
        "category": food.get("category", "food"),
        "provides_key": key,
        "per_pack": per_pack,
        "needs_size": needs_size,
        "needs_kcal": key == "kcal" and "kcal" not in per_pack,
        "chilled": flags["chilled"],
        "frozen": flags["frozen"],
        "action": "ignore" if flags["chilled"] else "add",
        "shelf_days": food.get("shelf_days"),
    }


def item_generic(item: dict[str, Any], generic_foods: dict[str, Any], catalogue: dict[str, Any] | None) -> str | None:
    """Which generic food an existing stock item is, if any."""
    if item.get("generic"):
        return item["generic"]
    preset = next((p for p in (catalogue or {}).get("presets", []) if p["name"] == item.get("name")), None)
    if preset and preset.get("generic"):
        return preset["generic"]
    # Fall back to explicit aliases, only within the same category ("water" never matches a hygiene item)
    name = str(item.get("name") or "").lower()
    for food in generic_foods.get("foods", []):
        if food.get("category", "food") != item.get("category", "food"):
            continue
        for alias in food.get("aliases", []):
            if re.search(rf"\b{re.escape(alias.lower())}\b", name):
                return food["key"]
    return None


def find_item_for_generic(items: list[dict[str, Any]], generic_key: str | None, generic_foods: dict[str, Any],
                          catalogue: dict[str, Any] | None) -> dict[str, Any] | None:
    """The stock item a suggestion should go into - shared items before ones kept for one person."""
    if not generic_key:
        return None
    matches = [i for i in items if not i.get("vehicle") and item_generic(i, generic_foods, catalogue) == generic_key]
    matches.sort(key=lambda i: bool(i.get("only_for")))
    return matches[0] if matches else None


def bucket_view(state: dict[str, Any], generic_foods: dict[str, Any], catalogue: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The To sort list: each unknown barcode with its lookup, suggestion and target item."""
    bucket = (state.get("barcodes") or {}).get("bucket") or {}
    items = state.get("items", [])
    out = []
    for code, entry in bucket.items():
        product = entry.get("product")
        suggestion = suggest(product, generic_foods) if product else None
        target = find_item_for_generic(items, suggestion["generic"], generic_foods, catalogue) if suggestion else None
        out.append({
            "barcode": code,
            "count": entry.get("count", 0),
            "first_seen": entry.get("first_seen"),
            "last_seen": entry.get("last_seen"),
            "lookup": entry.get("lookup", "pending"),
            "product": product,
            "label": label_of(product) or code,
            "suggestion": suggestion,
            "target_item_id": target["id"] if target else None,
            "target_item_name": target["name"] if target else None,
        })
    out.sort(key=lambda e: (e["last_seen"] or "", e["barcode"]), reverse=True)
    return out
