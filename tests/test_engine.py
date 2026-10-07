"""Unit tests for the Readiness engine (pure Python, no Home Assistant needed). See support.py to run."""

from __future__ import annotations

import unittest
from datetime import date

from support import data, module

engine = module("engine")

PROFILES = data("profiles.json")
CATALOGUE = data("catalogue.json")
TODAY = date(2026, 1, 15)  # heating season


def household(people=2, pets=(), days=7, profile="strictest", **extra):
    return {
        "target_days": days,
        "profile": profile,
        "people": [{"id": f"p{i}", "name": f"P{i}", "age_band": "adult", "meds": []} for i in range(people)],
        "pets": list(pets),
        **extra,
    }


def item(key, per_unit, qty, expires=None, name=None, **extra):
    return {
        "id": name or key,
        "name": name or key,
        "category": "x",
        "unit": "pcs",
        "provides": {key: per_unit},
        "batches": [{"id": "b1", "qty": qty, "expires": expires}],
        **extra,
    }


def req(result, key):
    return next(r for r in result["requirements"] if r["key"] == key)


class ProfileTests(unittest.TestCase):
    def test_strictest_takes_max_water_and_days(self):
        resolved = engine.resolve_requirements(PROFILES, "strictest")
        water = next(r for r in resolved["requirements"] if r["key"] == "water_l")
        self.assertEqual(water["qty"], 3)
        self.assertNotIn("fi_72h", water["sources"])
        self.assertEqual(resolved["recommended_days"], 7)
        self.assertIn("iodine", {r["key"] for r in resolved["requirements"]})

    def test_single_profile(self):
        resolved = engine.resolve_requirements(PROFILES, "fi_72h")
        water = next(r for r in resolved["requirements"] if r["key"] == "water_l")
        self.assertEqual(water["qty"], 2)
        self.assertEqual(resolved["recommended_days"], 3)
        self.assertNotIn("iodine", {r["key"] for r in resolved["requirements"]})


class ScalingTests(unittest.TestCase):
    def test_water_scales_with_people_pets_and_days(self):
        dog = {"id": "d", "name": "Rex", "species": "dog", "weight_kg": 20}
        state = {"household": household(people=2, pets=[dog], days=7), "items": [item("water_l", 5, 6)]}
        r = req(engine.evaluate(state, PROFILES, today=TODAY), "water_l")
        self.assertAlmostEqual(r["daily"], 2 * 3 + 20 * 0.06)
        self.assertAlmostEqual(r["required"], 7.2 * 7, places=1)
        self.assertAlmostEqual(r["days"], round(30 / 7.2, 1))
        self.assertEqual(r["status"], "warn")

    def test_kcal_uses_age_bands_and_override(self):
        h = household(people=0)
        h["people"] = [
            {"id": "a", "name": "A", "age_band": "adult"},
            {"id": "c", "name": "C", "age_band": "child"},
            {"id": "x", "name": "X", "age_band": "adult", "kcal": 3000},
        ]
        r = req(engine.evaluate({"household": h, "items": []}, PROFILES, today=TODAY), "kcal")
        self.assertEqual(r["daily"], 2250 + 1600 + 3000)

    def test_no_pets_means_no_pet_food_requirement(self):
        result = engine.evaluate({"household": household(), "items": []}, PROFILES, today=TODAY)
        self.assertNotIn("pet_food_g", {r["key"] for r in result["requirements"]})

    def test_seasonal_requirement_off_in_summer(self):
        result = engine.evaluate({"household": household(), "items": []}, PROFILES, today=date(2026, 7, 1))
        self.assertEqual(req(result, "alt_heat_h")["status"], "off_season")


class CoverageTests(unittest.TestCase):
    def test_expired_batches_excluded_and_reported(self):
        state = {"household": household(people=1), "items": [item("water_l", 10, 3, expires="2026-01-01")]}
        result = engine.evaluate(state, PROFILES, today=TODAY)
        self.assertEqual(req(result, "water_l")["have"], 0)
        self.assertEqual(len(result["expired"]), 1)

    def test_expiring_soon(self):
        state = {"household": household(people=1), "items": [item("water_l", 10, 3, expires="2026-02-01")]}
        result = engine.evaluate(state, PROFILES, today=TODAY, warn_days=30)
        self.assertEqual(result["expiring"][0]["days_left"], 17)

    def test_weakest_link_sets_days_covered(self):
        state = {
            "household": household(people=1, days=7),
            "items": [
                item("water_l", 1, 30),
                item("kcal", 2250, 3),
                item("warmth", 1, 1),
                item("radio", 1, 1),
                item("first_aid", 1, 1),
            ],
        }
        result = engine.evaluate(state, PROFILES, today=TODAY)
        self.assertEqual(result["days_covered"], 3.0)
        self.assertEqual(result["weakest"]["key"], "kcal")
        self.assertFalse(result["target_met"])

    def test_meds_reorder(self):
        h = household(people=1, days=7)
        h["people"][0]["meds"] = [{"id": "m1", "name": "Pill", "per_day": 2, "stock": 30, "reorder_lead_days": 7}]
        result = engine.evaluate({"household": h, "items": []}, PROFILES, today=TODAY)
        med = result["meds"][0]
        self.assertEqual(med["days"], 15)
        self.assertEqual(med["reorder_on"], "2026-01-16")  # 15 - 7 target - 7 lead = 1 day
        self.assertFalse(med["reorder_due"])
        self.assertIn("med:m1", {r["key"] for r in result["requirements"]})

    def test_shopping_suggests_preset_counts(self):
        state = {"household": household(people=2, days=7), "items": []}
        result = engine.evaluate(state, PROFILES, catalogue=CATALOGUE, today=TODAY)
        water = next(s for s in result["shopping"] if s["key"] == "req:water_l")
        self.assertIn("21 × Bottled water 2 L", water["summary"])
        self.assertTrue(result["shopping"][0]["critical"])


class KitTests(unittest.TestCase):
    def test_kit_readiness_seasonal_and_per_seat(self):
        kit = {
            "id": "car",
            "name": "Car",
            "type": "car",
            "seats": 5,
            "items": [
                {"id": "a", "name": "Blanket", "qty": 1, "per_seat": True, "packed": False},
                {"id": "b", "name": "Scraper", "qty": 1, "packed": True, "months": [12, 1]},
                {"id": "c", "name": "Sunscreen", "qty": 1, "packed": False, "months": [7]},
                {"id": "d", "name": "Water", "qty": 1, "packed": True, "expires": "2026-01-01"},
            ],
        }
        result = engine.evaluate({"household": household(), "items": [], "kits": [kit]}, PROFILES, today=TODAY)
        k = result["kits"][0]
        self.assertEqual(k["total"], 3)
        self.assertEqual(k["ready_pct"], 33)
        self.assertEqual(k["missing"][0]["qty"], 5)
        self.assertEqual(k["seasonal_off"], ["c"])
        self.assertTrue(k["check_due"])


def person(pid, band="adult", **extra):
    return {"id": pid, "name": pid.title(), "age_band": band, "meds": [], **extra}


def food(name, kcal, qty, **extra):
    return {"id": name, "name": name, "category": "food", "unit": "pcs", "provides": {"kcal": kcal},
            "batches": [{"id": "b", "qty": qty, "expires": None}], **extra}


class AllocationTests(unittest.TestCase):
    """Who eats what: only_for / not_for / selective eaters split stock per person."""

    def run_food(self, people, items, days=7, pets=()):
        h = {"target_days": days, "profile": "strictest", "people": people, "pets": list(pets)}
        return engine.evaluate({"household": h, "items": items}, PROFILES, CATALOGUE, today=TODAY)

    def per(self, row):
        return {c["id"]: c["days"] for c in row["per_consumer"]}

    def test_unrestricted_matches_simple_total(self):
        result = self.run_food([person("a"), person("b"), person("c", "child")], [food("Rice", 3600, 5)])
        r = req(result, "kcal")
        self.assertEqual(r["days"], round(18000 / (2250 + 2250 + 1600), 1))
        self.assertFalse(r["restricted"])
        self.assertEqual(r["per_consumer"], [])
        self.assertIsNone(r["limited_to"])

    def test_selective_child_with_their_own_milk(self):
        """Robert & Olave share rice/fish/UHT; Peter (selective) only has his milk."""
        people = [person("robert", kcal=2500), person("olave"), person("peter", "child", selective=True)]
        items = [
            food("Rice 1 kg", 3600, 2),
            food("Tinned fish 120 g", 250, 12),
            food("UHT milk 1 L", 470, 4),
            food("Peter's milk", 4200, 5, only_for=["peter"]),
        ]
        r = req(self.run_food(people, items), "kcal")
        self.assertEqual(self.per(r), {"robert": 2.5, "olave": 2.5, "peter": 13.1})
        self.assertEqual(r["days"], 2.5)
        self.assertEqual(r["limited_to"], "Robert & Olave")
        self.assertEqual(r["have"], 33080)
        self.assertEqual(r["shortfall"], 21170)  # adults only - Peter's surplus can't cover them
        shop = [s for s in self.run_food(people, items)["shopping"] if s["key"].startswith("req:kcal")]
        self.assertEqual([s["summary"] for s in shop], ["Food that keeps (no fridge) for Robert & Olave: 6 × Rice 1 kg"])

    def test_shared_bread_and_excluded_fish(self):
        people = [person("dad"), person("son", "child")]
        items = [
            food("Milk", 470, 6, only_for=["son"]),
            food("Bread", 4000, 1),
            food("Tuna", 250, 10, not_for=["son"]),
        ]
        r = req(self.run_food(people, items), "kcal")
        # Everyone shares the bread, so they bottom out together: 9320 / 3850
        self.assertEqual(self.per(r), {"dad": 2.4, "son": 2.4})
        # ...but each is only shown what they can actually eat
        items = {c["id"]: c["items"] for c in r["per_consumer"]}
        self.assertEqual(items, {"dad": ["Bread", "Tuna"], "son": ["Milk", "Bread"]})
        self.assertIsNone(r["limited_to"])
        self.assertTrue(r["restricted"])

    def test_selective_eater_needs_also_for(self):
        people = [person("dad"), person("son", "child", selective=True)]
        items = [food("Rice", 3600, 10), food("Bread", 1600, 7, also_for=["son"])]
        r = req(self.run_food(people, items), "kcal")
        # Son only counts the bread (11200 / 1600); dad keeps the rice to himself (36000 / 2250)
        self.assertEqual(self.per(r), {"son": 7.0, "dad": 16.0})
        items[1]["also_for"] = []
        r = req(self.run_food(people, items), "kcal")
        self.assertEqual(self.per(r)["son"], 0)

    def test_starved_person_does_not_drag_others_down(self):
        people = [person("a"), person("b")]
        r = req(self.run_food(people, [food("A's food", 2250, 10, only_for=["a"])]), "kcal")
        self.assertEqual(self.per(r), {"b": 0, "a": 10})
        self.assertEqual(r["days"], 0)
        self.assertEqual(r["shortfall"], 2250 * 7)  # only b is short

    def test_only_for_removed_person_not_counted(self):
        r = req(self.run_food([person("a")], [food("Gone", 1000, 5, only_for=["ghost"])]), "kcal")
        self.assertEqual(r["have"], 0)
        self.assertEqual(r["days"], 0)

    def test_pet_food_split_per_pet(self):
        pets = [{"id": "rex", "name": "Rex", "species": "dog", "weight_kg": 20},
                {"id": "tom", "name": "Tom", "species": "cat", "weight_kg": 5}]
        items = [
            {"id": "d", "name": "Dog food", "provides": {"pet_food_g": 2000}, "batches": [{"qty": 1}], "only_for": ["rex"]},
            {"id": "c", "name": "Cat food", "provides": {"pet_food_g": 1500}, "batches": [{"qty": 1}], "only_for": ["tom"]},
        ]
        r = req(self.run_food([person("a")], items, pets=pets), "pet_food_g")
        self.assertEqual(self.per(r), {"rex": 5.0, "tom": 20.0})
        self.assertEqual(r["limited_to"], "Rex")

    def test_many_consumers_fall_back_to_shared_pool(self):
        levels = engine.allocate([1.0] * 14, {1: 14.0}, max_consumers=12)
        self.assertEqual(len(levels), 1)
        self.assertAlmostEqual(levels[0]["days"], 1.0)


class StapleTests(unittest.TestCase):
    def test_must_have_days_and_prep_water(self):
        peter = person("peter", "child", staples=[{"id": "milk", "name": "Milk", "per_day": 2, "unit": "bottle",
                                                    "water_l_per_day": 0.4}])
        items = [food("Peter's milk", 4200, 5, only_for=["peter"])]
        items[0]["provides"]["staple:milk"] = 14
        h = {"target_days": 7, "profile": "strictest", "people": [peter], "pets": []}
        result = engine.evaluate({"household": h, "items": items}, PROFILES, CATALOGUE, today=TODAY)
        milk = req(result, "staple:milk")
        self.assertEqual((milk["days"], milk["name"], milk["category"], milk["critical"]), (35.0, "Milk (Peter)", "food", True))
        self.assertEqual(req(result, "water_l")["daily"], 3.4)

    def test_short_must_have_suggests_linked_item(self):
        peter = person("peter", "child", staples=[{"id": "milk", "name": "Milk", "per_day": 2, "unit": "bottle"}])
        items = [food("Peter's milk", 4200, 0, only_for=["peter"])]
        items[0]["provides"]["staple:milk"] = 14
        h = {"target_days": 7, "profile": "strictest", "people": [peter], "pets": []}
        result = engine.evaluate({"household": h, "items": items}, PROFILES, CATALOGUE, today=TODAY)
        shop = {s["key"]: s["summary"] for s in result["shopping"]}
        self.assertEqual(shop["req:staple:milk"], "Milk (Peter): 1 × Peter's milk")
        self.assertEqual(shop["req:kcal"], "Food that keeps (no fridge): 3 × Peter's milk")


ENDURANCE = {"id": "en", "name": "Endurance", "capacity_kwh": 67, "reserve_pct": 30, "v2l": False, "level": 64}
DISCOVERY = {"id": "di", "name": "Discovery", "capacity_kwh": 47, "reserve_pct": 30, "v2l": True, "level": 55}


class VehicleTests(unittest.TestCase):
    """Cars as power: only charge above the driving reserve, and only for loads their sockets can run."""

    def run_power(self, people=3, devices=(), vehicles=(), items=()):
        h = household(people=people)
        h["devices"] = list(devices)
        h["vehicles"] = [dict(v) for v in vehicles]
        result = engine.evaluate({"household": h, "items": list(items)}, PROFILES, CATALOGUE, today=TODAY)
        return result, req(result, "power_wh")

    def test_usb_only_car_charges_phones(self):
        result, r = self.run_power(vehicles=[ENDURANCE])
        # 67 kWh x (64% - 30% reserve) x 10% through the car's sockets = 2278 Wh; phones 3 x 15 Wh/day
        self.assertEqual(r["days"], round(2278 / 45, 1))
        car = result["vehicles"][0]
        self.assertEqual((car["spare_pct"], car["to_devices_kwh"], car["efficiency_pct"]), (34.0, 2.28, 10))

    def test_only_v2l_car_runs_mains_appliances(self):
        fridge = {"id": "fridge", "name": "Fridge-freezer", "wh_per_day": 1000}
        bank = {"id": "pb", "name": "Power bank", "provides": {"power_wh": 24}, "batches": [{"qty": 1}]}
        _, r = self.run_power(devices=[fridge], vehicles=[ENDURANCE, DISCOVERY], items=[bank])
        per = {c["id"]: c for c in r["per_consumer"]}
        # Discovery's V2L: 47 kWh x 25% x 70% = 8225 Wh, and only it can run the fridge
        self.assertEqual(per["fridge"]["days"], 8.2)
        self.assertEqual(per["fridge"]["items"], ["Discovery"])
        self.assertEqual(per["phones"]["days"], round((2278 + 24) / 45, 1))
        self.assertEqual(r["limited_to"], "Fridge-freezer")

    def test_usb_device_can_use_car_sockets(self):
        router = {"id": "router", "name": "Router", "wh_per_day": 120, "needs": "usb"}
        _, r = self.run_power(people=0, devices=[router], vehicles=[ENDURANCE])
        self.assertEqual(r["days"], round(2278 / 120, 1))

    def test_below_reserve_or_unknown_level_counts_nothing(self):
        low = {**ENDURANCE, "level": 25}
        unknown = {**DISCOVERY, "level": None, "stale": True}
        result, r = self.run_power(vehicles=[low, unknown])
        self.assertEqual(r["have"], 0)
        self.assertEqual([v["to_devices_kwh"] for v in result["vehicles"]], [0.0, 0.0])
        self.assertTrue(result["vehicles"][1]["stale"])

    def test_shortfall_for_appliances_suggests_mains_capable_kit_never_a_car(self):
        fridge = {"id": "fridge", "name": "Fridge-freezer", "wh_per_day": 1000}
        result, _ = self.run_power(people=1, devices=[fridge], vehicles=[{**ENDURANCE, "level": 31}])
        power = {s["key"]: s["summary"] for s in result["shopping"] if s["key"].startswith("req:power_wh")}
        # The fridge needs mains sockets; phones are fine on a power bank; nobody is told to buy a car
        self.assertEqual(power["req:power_wh:fridge"], "Stored power for Fridge-freezer: 17 × Portable power station 500 Wh")
        self.assertEqual(power["req:power_wh:phones"], "Stored power for Phones & radio: 2 × Power bank 10,000 mAh")


if __name__ == "__main__":
    unittest.main()
