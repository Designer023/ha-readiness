"""Tests for barcode scanning: parsing, suggestions, the To sort bucket and per-pack stock.

Fixtures are trimmed copies of real Open Food Facts records. See support.py to run.
"""

from __future__ import annotations

import unittest
from datetime import date

from support import data, module

barcode = module("barcode")
engine = module("engine")
ops = module("ops")

GENERIC = data("generic_foods.json")
CATALOGUE = data("catalogue.json")
PROFILES = data("profiles.json")
KITS = data("kits.json")
TODAY = date(2026, 9, 25)

BENS = {  # 3487400006721 - precooked, so ~142 kcal/100 g rather than ~360 for dry rice
    "product_name": "Riz Basmati", "brands": "Ben's Original", "quantity": "220 g",
    "product_quantity": 220, "product_quantity_unit": "g",
    "categories_tags": ["en:plant-based-foods", "en:cereal-grains", "en:rices", "en:basmati-rices", "en:precooked-rices"],
    "nutriments": {"energy-kcal_100g": 141.818181818182},
}
ASDA_BEANS = {  # 21045622 - EAN-8 own brand with no pack size
    "product_name": "Baked Beans in a Rich Tomato Sauce", "brands": "Asda",
    "categories_tags": ["en:canned-vegetables", "en:prepared-vegetables", "en:baked-beans-in-tomato-sauce"],
    "nutriments": {"energy-kcal_100g": 91},
}
TESCO_TUNA = {  # 03341186
    "product_name": "TUNA CHUNKS", "brands": "TESCO", "quantity": "145 g",
    "categories_tags": ["en:tunas", "en:canned-tunas", "en:tuna-chunks"],
    "nutriments": {"energy-kcal_100g": 107.843137254902},
}
TESCO_GNOCCHI = {  # 5052909678823 - chilled
    "product_name": "Gnocchi", "brands": "Tesco", "quantity": "500 g e", "product_quantity": 500, "product_quantity_unit": "g",
    "categories_tags": ["en:pastas-and-dumplings", "en:fresh-pasta", "en:gnocchi", "en:potato-gnocchi"],
    "nutriments": {"energy-kcal_100g": 164},
}


def summary(record):
    return barcode.summarise(record)


class ParsingTests(unittest.TestCase):
    def test_pack_sizes(self):
        cases = {
            "220 g": (220, "g"), "6 x 25 g": (150, "g"), "1.5 kg": (1500, "g"), "500ml": (500, "ml"),
            "2 L": (2000, "ml"), "4x120g": (480, "g"), "1,5 l": (1500, "ml"), "500 g e": (500, "g"),
        }
        for text, (amount, unit) in cases.items():
            self.assertEqual(barcode.parse_quantity(text), {"amount": amount, "unit": unit}, text)
        self.assertIsNone(barcode.parse_quantity("250"))  # no unit - ambiguous
        self.assertIsNone(barcode.parse_quantity(None))
        self.assertEqual(barcode.parse_quantity("?", 0.5, "kg"), {"amount": 500, "unit": "g"})

    def test_energy_falls_back_to_kilojoules(self):
        self.assertEqual(barcode.kcal_per_100({"energy-kj_100g": 1500}), 358.5)
        self.assertIsNone(barcode.kcal_per_100({}))

    def test_barcodes(self):
        self.assertEqual(barcode.normalise_barcode(" 5010-123 456789 "), "5010123456789")
        self.assertEqual(barcode.normalise_barcode("21045622"), "21045622")
        self.assertIsNone(barcode.normalise_barcode("abc"))


class SuggestionTests(unittest.TestCase):
    def test_bens_precooked_rice_is_rice_with_its_own_calories(self):
        s = barcode.suggest(summary(BENS), GENERIC)
        self.assertEqual((s["generic"], s["per_pack"], s["needs_size"], s["action"]), ("rice", {"kcal": 312}, False, "add"))
        self.assertEqual(barcode.label_of(summary(BENS)), "Ben's Original Riz Basmati 220 g")

    def test_own_brand_without_pack_size_is_flagged(self):
        s = barcode.suggest(summary(ASDA_BEANS), GENERIC)
        self.assertEqual(s["generic"], "tinned_beans")
        self.assertTrue(s["needs_size"])
        self.assertEqual(s["per_pack"], {"kcal": round(91 * 415 / 100)})  # typical 415 g tin until you correct it

    def test_tesco_tuna(self):
        s = barcode.suggest(summary(TESCO_TUNA), GENERIC)
        self.assertEqual((s["generic"], s["per_pack"]), ("tinned_fish", {"kcal": 156}))

    def test_chilled_food_suggests_ignore(self):
        s = barcode.suggest(summary(TESCO_GNOCCHI), GENERIC)
        self.assertTrue(s["chilled"])
        self.assertEqual(s["action"], "ignore")

    def test_water_and_pet_food_count_volume_and_weight(self):
        water = barcode.suggest(summary({"quantity": "6 x 500 ml", "categories_tags": ["en:beverages", "en:waters"]}), GENERIC)
        self.assertEqual((water["generic"], water["per_pack"]), ("water", {"water_l": 3.0}))
        cat = barcode.suggest(summary({"quantity": "12 x 85 g", "categories_tags": ["en:pet-food", "en:cat-food"]}), GENERIC)
        self.assertEqual((cat["generic"], cat["per_pack"]), ("pet_cat", {"pet_food_g": 1020}))

    def test_existing_items_are_recognised(self):
        def gen(name, category="food"):
            return barcode.item_generic({"name": name, "category": category}, GENERIC, CATALOGUE)

        self.assertEqual(gen("Rice 1 kg"), "rice")  # from the preset
        self.assertEqual(gen("Flour (for bread)"), "flour")  # renamed - matched by alias
        self.assertIsNone(gen("Peter's milk"))
        self.assertIsNone(gen("Baby wipes", "hygiene"))


def fresh_state():
    state = ops.default_state(KITS, TODAY)
    state["household"]["people"] = [{"id": "robert", "name": "Robert", "age_band": "adult"}]
    state["items"] = [{
        "id": "rice", "name": "Rice 1 kg", "category": "food", "unit": "bag", "provides": {"kcal": 3600},
        "batches": [{"id": "b0", "qty": 1, "expires": "2026-12-01"}],
    }]
    return state


def run(state, op, data):
    return ops.apply(state, op, data, TODAY, "2026-09-25T10:00:00+01:00", KITS, GENERIC)


class BucketTests(unittest.TestCase):
    def test_scan_sort_once_then_straight_in(self):
        s = fresh_state()
        for n in range(3):
            s, res = run(s, "barcode.scan", {"barcode": "3487400006721"})
            self.assertEqual((res["result"], res["count"], res["new"]), ("queued", n + 1, n == 0))
        self.assertTrue(res["lookup"])
        s, _ = run(s, "barcode.lookup_result", {"barcode": "3487400006721", "status": "found", "product": summary(BENS)})

        view = engine.evaluate(s, PROFILES, CATALOGUE, TODAY, generic_foods=GENERIC)["to_sort"]
        self.assertEqual((view[0]["count"], view[0]["target_item_id"], view[0]["suggestion"]["per_pack"]), (3, "rice", {"kcal": 312}))

        s, res = run(s, "barcode.assign", {"barcode": "3487400006721", "item_id": "rice", "provides": {"kcal": 312}})
        self.assertEqual((res["result"], res["count"]), ("assigned", 3))
        self.assertEqual(s["barcodes"]["bucket"], {})
        scanned = next(b for b in s["items"][0]["batches"] if b.get("barcode"))
        self.assertEqual((scanned["qty"], scanned["provides"], scanned["expires"]), (3, {"kcal": 312}, "2028-09-24"))

        s, res = run(s, "barcode.scan", {"barcode": "3487400006721"})
        self.assertEqual((res["result"], res["item_name"], res["packs"]), ("added", "Rice 1 kg", 5))
        # Generic Rice now holds a 1 kg bag of dry rice plus 4 precooked pouches, each counted properly
        totals = engine.stock_totals(s["items"], TODAY)
        self.assertEqual(totals["kcal"], 3600 + 4 * 312)

    def test_use_takes_that_products_oldest_pack_first(self):
        s = fresh_state()
        s, _ = run(s, "barcode.assign", {"barcode": "3487400006721", "item_id": "rice", "provides": {"kcal": 312}, "count": 2})
        s, res = run(s, "barcode.scan", {"barcode": "3487400006721", "mode": "use"})
        self.assertEqual(res["result"], "used")
        batches = {b["id"]: b["qty"] for b in s["items"][0]["batches"]}
        self.assertEqual(batches["b0"], 1)  # the older bag of dry rice is untouched
        self.assertEqual(sum(batches.values()), 2)

    def test_new_item_ignore_forget_and_undo(self):
        s = fresh_state()
        s, _ = run(s, "barcode.scan", {"barcode": "21045622"})
        s, _ = run(s, "barcode.lookup_result", {"barcode": "21045622", "status": "found", "product": summary(ASDA_BEANS)})
        s, res = run(s, "barcode.assign", {"barcode": "21045622", "new_item": {"generic": "tinned_beans"}, "provides": {"kcal": 378}})
        beans = next(i for i in s["items"] if i["id"] == res["item_id"])
        self.assertEqual((beans["name"], beans["generic"], beans["provides"], beans["unit"]), ("Tinned beans & pulses", "tinned_beans", {"kcal": 378}, "pack"))

        def packs():
            return sum(b["qty"] for b in next(i for i in s["items"] if i["id"] == beans["id"])["batches"])

        self.assertEqual(packs(), 1)
        s, res = run(s, "barcode.scan", {"barcode": "21045622"})
        self.assertEqual(packs(), 2)
        s, _ = run(s, "barcode.unscan", {"barcode": "21045622", **res})
        self.assertEqual(packs(), 1)

        s, _ = run(s, "barcode.scan", {"barcode": "5052909678823"})
        s, _ = run(s, "barcode.assign", {"barcode": "5052909678823", "ignore": True})
        s, res = run(s, "barcode.scan", {"barcode": "5052909678823"})
        self.assertEqual(res["result"], "ignored")
        s, _ = run(s, "barcode.forget", {"barcode": "5052909678823"})
        s, res = run(s, "barcode.scan", {"barcode": "5052909678823"})
        self.assertEqual(res["result"], "queued")
        s, _ = run(s, "barcode.unscan", {"barcode": "5052909678823", **res})
        self.assertNotIn("5052909678823", s["barcodes"]["bucket"])

    def test_deleted_item_puts_barcode_back_in_bucket(self):
        s = fresh_state()
        s, _ = run(s, "barcode.assign", {"barcode": "03341186", "new_item": {"generic": "tinned_fish"}, "provides": {"kcal": 156}})
        fish = next(i for i in s["items"] if i.get("generic") == "tinned_fish")
        s, _ = run(s, "item.delete", {"id": fish["id"]})
        s, res = run(s, "barcode.scan", {"barcode": "03341186"})
        self.assertEqual(res["result"], "queued")

    def test_scanned_batches_keep_the_items_other_links(self):
        """A must-have linked on the item still counts for scanned tins of it."""
        item = {"id": "m", "name": "Peter's milk", "provides": {"kcal": 2100, "staple:milk": 14},
                "batches": [{"id": "s", "qty": 2, "barcode": "123", "provides": {"kcal": 2000}}]}
        totals = engine.stock_totals([item], TODAY)
        self.assertEqual((totals["kcal"], totals["staple:milk"]), (4000, 28))


if __name__ == "__main__":
    unittest.main()
