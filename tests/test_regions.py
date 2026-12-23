"""Unit tests for region packs (pure Python). See support.py to run."""

from __future__ import annotations

import json
import re
import unittest
from datetime import date

from support import ROOT, data, module

ops = module("ops")
regions = module("regions")

KITS = data("kits.json")
BASE = data("plan_templates.json")
PACKS = regions.load_packs(ROOT / "data" / "regions")
TODAY = date(2026, 12, 23)
PLACEHOLDERS = re.compile(r"\{(emergency|non_urgent|report_power_cut)\}")


def ids():
    n = iter(range(1000))
    return lambda: f"id{next(n)}"


class PackTests(unittest.TestCase):
    def test_every_pack_fills_every_placeholder(self):
        for code, pack in PACKS.items():
            with self.subTest(code=code):
                text = json.dumps(regions.render(BASE, pack), ensure_ascii=False)
                self.assertIsNone(PLACEHOLDERS.search(text))
                self.assertIn("{child}", text)  # left for the panel

    def test_every_pack_names_a_known_profile(self):
        known = {p["id"] for p in data("profiles.json")["profiles"]} | {"strictest"}
        for code, pack in PACKS.items():
            with self.subTest(code=code):
                self.assertIn(pack.get("default_profile", "strictest"), known)
                for profile in pack.get("profile_by_country", {}).values():
                    self.assertIn(profile, known)

    def test_uk_wording_is_unchanged(self):
        gb = regions.render(BASE, PACKS["GB"])
        self.assertEqual(gb["numbers"][0]["phone"], "999 or 112")
        self.assertEqual(len(gb["muster"]["reach_emergency"]), 4)
        steps = [s["do"] for p in gb["plans"] for s in p["steps"]]
        self.assertIn("Report it on 105 and start outage mode", steps)
        self.assertIn("Call 999 once you're out", steps)
        self.assertIn("Call 999 (or 111 if it isn't urgent)", steps)

    def test_portugal(self):
        pt = regions.render(BASE, PACKS["PT"])
        phones = [n["phone"] for n in pt["numbers"]]
        self.assertEqual(phones[0], "112")
        self.assertIn("808 24 24 24", phones)
        steps = [s["do"] for p in pt["plans"] for s in p["steps"]]
        self.assertIn("Call 112 (or SNS 24 (808 24 24 24) if it isn't urgent)", steps)
        self.assertNotIn("Ofcom", json.dumps(pt))


class PlanTemplateTests(unittest.TestCase):
    def test_portugal_adds_its_plans_and_drops_snow(self):
        keys = [p["key"] for p in regions.render(BASE, PACKS["PT"])["plans"]]
        self.assertNotIn("snow", keys)
        for key in ("earthquake", "tsunami", "wildfire", "flash_flood", "leave10", "stay"):
            self.assertIn(key, keys)
        self.assertIn("snow", [p["key"] for p in regions.render(BASE, PACKS["GB"])["plans"]])

    def test_staying_in_has_timed_steps(self):
        stay = next(p for p in regions.render(BASE, PACKS["PT"])["plans"] if p["key"] == "stay")
        self.assertEqual([s["after_hours"] for s in stay["steps"] if s.get("after_hours")], [6, 24, 72])

    def test_radio_is_seeded_and_follows_a_region_switch(self):
        gb, pt = regions.render(BASE, PACKS["GB"]), regions.render(BASE, PACKS["PT"])
        plan = ops.default_state(KITS, TODAY, gb)["plan"]
        self.assertEqual(plan["radio"], gb["radio"])
        moved, _ = regions.switch_plan(plan, gb, pt, ids())
        self.assertIn("Antena 1", moved["radio"])
        plan["radio"] = "Radio Comercial 97.4"
        kept, _ = regions.switch_plan(plan, gb, pt, ids())
        self.assertEqual(kept["radio"], "Radio Comercial 97.4")


class ResolveTests(unittest.TestCase):
    def test_choice_then_stored_then_country(self):
        self.assertEqual(regions.resolve(PACKS, "PT", "GB", "GB"), "PT")
        self.assertEqual(regions.resolve(PACKS, "auto", "GB", "PT"), "GB")
        self.assertEqual(regions.resolve(PACKS, "auto", None, "PT"), "PT")
        self.assertEqual(regions.resolve(PACKS, "auto", None, "de"), "EU")
        self.assertEqual(regions.resolve(PACKS, None, None, "US"), "GB")
        self.assertEqual(regions.resolve(PACKS, "XX", "nope", None), "GB")


class CurrencyTests(unittest.TestCase):
    def test_home_assistant_currency_wins(self):
        profiles, catalogue = data("profiles.json"), data("catalogue.json")
        symbol = regions.apply_currency(profiles, catalogue, PACKS["GB"], "EUR")
        self.assertEqual(symbol, "€")
        cash = next(r for r in profiles["base"] if r["category"] == "cash")
        self.assertEqual(cash["unit"], "€")
        self.assertIn("Cash (€)", [p["name"] for p in catalogue["presets"]])

    def test_pack_currency_is_the_fallback(self):
        self.assertEqual(regions.apply_currency(data("profiles.json"), data("catalogue.json"), PACKS["GB"], None), "£")
        self.assertEqual(regions.currency_symbol("xyz"), "XYZ")


class SwitchTests(unittest.TestCase):
    def test_new_install_records_its_region(self):
        pt = regions.render(BASE, PACKS["PT"])
        state = ops.default_state(KITS, TODAY, pt, "eu")
        self.assertEqual(state["plan"]["region"], "PT")
        self.assertEqual(state["household"]["profile"], "eu")

    def test_switch_keeps_what_you_changed(self):
        gb, pt = regions.render(BASE, PACKS["GB"]), regions.render(BASE, PACKS["PT"])
        plan = ops.default_state(KITS, TODAY, gb)["plan"]
        plan["numbers"].append({"id": "mine", "label": "Grandma", "phone": "912 345 678"})
        plan["numbers"][1]["phone"] = "111 (edited)"
        plan["muster"]["do_not"] = ["My own rule"]

        new, report = regions.switch_plan(plan, gb, pt, ids())
        phones = [n["phone"] for n in new["numbers"]]
        self.assertEqual(phones[:4], ["112", "808 24 24 24", "800 250 250", "800 506 506"])
        self.assertIn("912 345 678", phones)
        self.assertIn("111 (edited)", phones)
        self.assertNotIn("0345 988 1188", phones)
        self.assertEqual(new["muster"]["do_not"], ["My own rule"])
        self.assertEqual(new["muster"]["reach_emergency"], pt["muster"]["reach_emergency"])
        self.assertEqual(new["region"], "PT")
        self.assertIn("Grandma", report["kept"])
        self.assertIn("reach_emergency", report["muster"])

    def test_switching_back_and_forth_does_not_duplicate(self):
        gb, pt = regions.render(BASE, PACKS["GB"]), regions.render(BASE, PACKS["PT"])
        plan = ops.default_state(KITS, TODAY, gb)["plan"]
        there, _ = regions.switch_plan(plan, gb, pt, ids())
        back, _ = regions.switch_plan(there, pt, gb, ids())
        self.assertEqual([n["phone"] for n in back["numbers"]], [n["phone"] for n in gb["numbers"]])


if __name__ == "__main__":
    unittest.main()
