"""Unit tests for Readiness state ops (pure Python). See support.py to run."""

from __future__ import annotations

import json
import unittest
from datetime import date

from support import ROOT, data, module

ops = module("ops")
regions = module("regions")

KITS = data("kits.json")
TODAY = date(2026, 9, 24)
NOW = "2026-09-24T10:00:00+01:00"


def fresh():
    return ops.default_state(KITS, TODAY)


def run(state, op, data):
    return ops.apply(state, op, data, TODAY, NOW, KITS)


class ItemTests(unittest.TestCase):
    def test_consume_is_fifo_by_expiry(self):
        s, res = run(fresh(), "item.save", {"name": "Water", "provides": {"water_l": 2}, "batches": [
            {"qty": 3, "expires": "2027-06-01"}, {"qty": 2, "expires": "2026-12-01"}, {"qty": 4, "expires": None}]})
        s, _ = run(s, "item.adjust", {"id": res["id"], "delta": -3})
        batches = {b["expires"]: b["qty"] for b in s["items"][0]["batches"]}
        self.assertEqual(batches, {"2027-06-01": 2, None: 4})

    def test_restock_uses_shelf_life_and_merges(self):
        s, res = run(fresh(), "item.save", {"name": "Rice", "shelf_days": 10, "provides": {"kcal": 3600}})
        s, _ = run(s, "item.adjust", {"id": res["id"], "delta": 1})
        s, _ = run(s, "item.adjust", {"id": res["id"], "delta": 2})
        self.assertEqual(s["items"][0]["batches"], [{"id": s["items"][0]["batches"][0]["id"], "qty": 3, "expires": "2026-10-04"}])

    def test_apply_does_not_mutate_on_error(self):
        state = fresh()
        with self.assertRaises(ops.OpError):
            run(state, "item.save", {"name": ""})
        self.assertEqual(state["items"], [])

    def test_item_keeps_who_eats_it(self):
        s, res = run(fresh(), "item.save", {"name": "Milk", "only_for": ["peter", "peter", ""],
                                            "not_for": ["robert"], "also_for": None})
        item = s["items"][0]
        self.assertEqual((item["only_for"], item["not_for"], item["also_for"]), (["peter"], ["robert"], []))

    def test_household_gives_must_haves_ids_and_keeps_selective(self):
        s, _ = run(fresh(), "household.update", {"people": [
            {"name": "Peter", "age_band": "child", "selective": True,
             "staples": [{"name": "Milk", "per_day": 2, "unit": "bottle"}]}]})
        peter = s["household"]["people"][0]
        self.assertTrue(peter["selective"])
        self.assertTrue(peter["staples"][0]["id"])
        self.assertTrue(peter["id"])

    def test_vehicles_keep_settings_not_live_readings(self):
        s, _ = run(fresh(), "household.update", {"vehicles": [
            {"name": "Discovery", "battery_entity": "sensor.discovery_battery", "capacity_kwh": 47, "v2l": True,
             "level": 55, "level_at": "2026-09-24T14:54:00", "stale": False, "range_km": 133}]})
        car = s["household"]["vehicles"][0]
        self.assertTrue(car["id"])
        self.assertEqual({k for k in car if k != "id"}, {"name", "battery_entity", "capacity_kwh", "v2l"})

    def test_item_power_output(self):
        s, _ = run(fresh(), "item.save", {"name": "Station", "output": "ac"})
        s, _ = run(s, "item.save", {"name": "Bank", "output": "bogus"})
        self.assertEqual([i["output"] for i in s["items"]], ["ac", None])


class KitTaskTests(unittest.TestCase):
    def test_kit_from_template(self):
        s, res = run(fresh(), "kit.create", {"template": "car", "seats": 4})
        kit = s["kits"][0]
        self.assertEqual(kit["seats"], 4)
        self.assertTrue(any(i["months"] for i in kit["items"]))
        s, _ = run(s, "kit.item", {"kit_id": res["id"], "item_id": kit["items"][0]["id"], "packed": True})
        self.assertTrue(s["kits"][0]["items"][0]["packed"])

    def test_anchor_task_rolls_to_next_year(self):
        s = fresh()
        winter = next(t for t in s["tasks"] if t.get("anchor") == "10-01")
        self.assertEqual(winter["next_due"], "2026-10-01")
        s, _ = run(s, "task.complete", {"id": winter["id"]})
        self.assertEqual(next(t for t in s["tasks"] if t["id"] == winter["id"])["next_due"], "2027-10-01")

    def test_interval_task_and_snooze(self):
        s, res = run(fresh(), "task.save", {"name": "Test", "interval_days": 30, "next_due": "2026-09-01"})
        s, _ = run(s, "task.snooze", {"id": res["id"], "days": 7})
        self.assertEqual(next(t for t in s["tasks"] if t["id"] == res["id"])["next_due"], "2026-10-01")
        s, _ = run(s, "task.complete", {"id": res["id"]})
        self.assertEqual(next(t for t in s["tasks"] if t["id"] == res["id"])["next_due"], "2026-10-24")


class ShoppingOutageTests(unittest.TestCase):
    def test_generated_items_marked_bought(self):
        s, _ = run(fresh(), "shopping.update", {"id": "auto:req:water_l", "status": "completed"})
        self.assertEqual(s["shopping_bought"], {"req:water_l": "2026-09-24"})
        s, _ = run(s, "shopping.update", {"id": "auto:req:water_l", "status": "needs_action"})
        self.assertEqual(s["shopping_bought"], {})

    def test_outage_lifecycle(self):
        s, _ = run(fresh(), "outage.start", {})
        s, _ = run(s, "outage.log", {"text": "Used 2 L"})
        s, _ = run(s, "outage.end", {})
        self.assertFalse(s["outage"]["active"])
        self.assertEqual(len(s["outage"]["log"]), 3)


PACKS = regions.load_packs(ROOT / "data" / "regions")
TEMPLATES = regions.render(data("plan_templates.json"), PACKS["GB"])


class PlanTests(unittest.TestCase):
    def migrated(self, plan=None):
        return ops.migrate_plan(plan if plan is not None else {"locations": [], "notes": ""}, TEMPLATES)

    def test_first_migration_seeds_numbers_home_and_muster_once(self):
        plan = self.migrated()
        self.assertEqual(plan["numbers"][0]["phone"], "999 or 112")
        self.assertIn("0345 988 1188", [n["phone"] for n in plan["numbers"]])
        self.assertEqual([p["kind"] for p in plan["places"]], ["home"])
        self.assertIn("Nobody goes looking", plan["muster"]["stay_put"])
        # Deleting the seeded numbers sticks
        plan["numbers"] = []
        self.assertEqual(self.migrated(plan)["numbers"], [])

    def test_old_contacts_and_meeting_points_are_kept(self):
        plan = self.migrated({"contacts": [{"name": "Dr Smith", "role": "GP", "phone": "01234"}],
                              "meeting_points": [{"name": "Church", "note": "if home is flooded"}]})
        self.assertIn({"label": "Dr Smith (GP)", "phone": "01234"},
                      [{k: n[k] for k in ("label", "phone")} for n in plan["numbers"]])
        self.assertEqual(plan["places"][-1]["name"], "Church")
        self.assertNotIn("contacts", plan)

    def test_save_gives_ids_to_nested_rows_and_drops_blank_fallbacks(self):
        s = fresh()
        s["plan"] = self.migrated()
        s, _ = run(s, "plan.save", {
            "household_name": " The Baden-Powells ",
            "circle": [{"name": "Grace", "roles": ["refuge", ""], "phone": "07700 900001"}],
            "plans": [{"title": "Major grid disruption and flooding", "steps": [
                {"who": "away", "do": "Come home", "fallbacks": ["Grace's house", "", "Florence's house"]}]}],
            "muster": {"stay_put": "Stay home", "checkins": {"start": "10:00", "end": "18:00", "every_hours": 4}},
        })
        plan = s["plan"]
        self.assertEqual(plan["household_name"], "The Baden-Powells")
        self.assertTrue(plan["circle"][0]["id"])
        self.assertEqual(plan["circle"][0]["roles"], ["refuge"])
        step = plan["plans"][0]["steps"][0]
        self.assertTrue(step["id"])
        self.assertEqual(step["fallbacks"], ["Grace's house", "Florence's house"])
        self.assertEqual(ops.checkin_times(plan["muster"]["checkins"]), ["10:00", "14:00", "18:00"])

    def test_outage_follows_a_plan_and_ticks_steps(self):
        s = fresh()
        s["plan"] = self.migrated()
        s, _ = run(s, "plan.save", {"plans": [{"title": "Major power cut", "steps": [{"do": "Report on 105"}]}]})
        plan = s["plan"]["plans"][0]
        s, _ = run(s, "outage.start", {"plan_id": "major power cut"})
        self.assertEqual(s["outage"]["plan_id"], plan["id"])
        s, _ = run(s, "outage.step", {"step_id": plan["steps"][0]["id"]})
        self.assertEqual(s["outage"]["done"], [plan["steps"][0]["id"]])
        s, _ = run(s, "outage.step", {"step_id": plan["steps"][0]["id"]})
        self.assertEqual(s["outage"]["done"], [])
        with self.assertRaises(ops.OpError):
            run(fresh(), "outage.start", {"plan_id": "no such plan"})

    def test_summary_for_phones(self):
        s = fresh()
        s["household"]["people"] = [{"id": "peter", "name": "Peter"}]
        s["plan"] = self.migrated()
        s, _ = run(s, "plan.save", {
            "places": s["plan"]["places"] + [{"name": "Grace's house", "kind": "rally"}],
            "plans": [{"title": "Grid and flood", "steps": [
                {"who": "at_home", "do": "Collect Peter", "where": "School"},
                {"who": "away", "do": "Come home", "fallbacks": ["Grace's house"]}],
                "do_not": ["Don't leave home to look for anyone"]}]})
        lines = ops.plan_summary(s, s["plan"]["plans"][0])
        self.assertEqual(lines[0], "• Whoever is at home: Collect Peter (School)")
        self.assertEqual(lines[1], "• Whoever is away from home: Come home. If not: Grace's house")
        self.assertIn("Meet: Home → Grace's house", lines)
        self.assertIn("Check-ins: 10:00 · 14:00 · 18:00", lines)
        self.assertEqual(ops.who_label("has:peter", s), "Whoever has Peter")

    def test_timed_steps_fall_due_in_order(self):
        s = fresh()
        s["plan"] = self.migrated()
        s, _ = run(s, "plan.save", {"plans": [{"title": "Staying in", "steps": [
            {"do": "Fill water"}, {"do": "Fridge food first", "after_hours": "6"},
            {"do": "Freezer food", "after_hours": 24}, {"do": "Leave", "after_hours": -3}]}]})
        plan = s["plan"]["plans"][0]
        self.assertEqual([st["after_hours"] for st in plan["steps"]], [None, 6.0, 24.0, 0.0])
        sched = ops.step_schedule(plan, 7, [])
        self.assertEqual([st["do"] for st in sched["due"]], ["Fridge food first"])
        self.assertEqual(sched["next"]["do"], "Freezer food")
        done = [plan["steps"][1]["id"]]
        self.assertEqual(ops.step_schedule(plan, 30, done)["due"][0]["do"], "Freezer food")
        self.assertIsNone(ops.step_schedule(plan, 30, done)["next"])
        self.assertEqual((ops.hours_label(6), ops.hours_label(72)), ("6 h", "3 days"))
        lines = ops.plan_summary(s, plan)
        self.assertEqual(lines[1], "• [after 6 h] Everyone: Fridge food first")

    def test_one_off_task_disappears_when_done(self):
        s, res = run(fresh(), "task.save", {"name": "Ask Sky for the free power-cut backup", "once": True})
        s, _ = run(s, "task.complete", {"id": res["id"]})
        self.assertNotIn(res["id"], [t["id"] for t in s["tasks"]])


class StorageUpgradeTests(unittest.TestCase):
    """ops.upgrade_state runs inside Home Assistant's Store when the file's version differs."""

    def defaults(self):
        return ops.default_state(KITS, TODAY)

    def test_first_format_is_filled_in(self):
        old = {  # a 1.1 file from before barcodes, cars and the household plan
            "household": {"target_days": 7, "profile": "strictest", "people": [{"id": "p1", "name": "A"}], "pets": []},
            "items": [{"id": "i1", "name": "Rice", "batches": []}],
            "kits": [], "tasks": [], "outage": {"active": False}, "shopping": [], "shopping_bought": {},
            "snoozed": {}, "sent": {"exp:x:30": "2026-09-01"},
            "plan": {"contacts": [{"name": "Dr Smith", "role": "GP", "phone": "01234"}], "meeting_points": [],
                     "locations": [], "notes": "spare key with next door"},
        }
        new = ops.upgrade_state(old, 1, 1, self.defaults(), TEMPLATES)
        self.assertEqual(new["barcodes"], {"known": {}, "ignored": {}, "bucket": {}})
        self.assertEqual((new["vehicle_last"], new["household"]["vehicles"]), ({}, []))
        self.assertEqual((new["items"], new["sent"]), (old["items"], old["sent"]))
        self.assertEqual(new["household"]["people"], old["household"]["people"])
        self.assertEqual(new["plan"]["notes"], "spare key with next door")
        self.assertIn("Dr Smith (GP)", [n["label"] for n in new["plan"]["numbers"]])

    def test_current_data_is_unchanged(self):
        current = ops.default_state(KITS, TODAY, TEMPLATES)
        current["items"] = [{"id": "i1", "name": "Rice", "batches": [{"id": "b", "qty": 5, "expires": None}]}]
        snapshot = json.loads(json.dumps(current))
        self.assertEqual(ops.upgrade_state(current, 1, 1, self.defaults(), TEMPLATES), snapshot)

    def test_newer_minor_version_is_kept_as_it_is(self):
        newer = {"household": {"people": []}, "something_new": [1, 2, 3]}
        self.assertEqual(ops.upgrade_state(dict(newer), 1, 4, self.defaults(), TEMPLATES), newer)

    def test_region_packs_upgrade_marks_old_plans_as_uk(self):
        old = ops.default_state(KITS, TODAY, TEMPLATES)
        old["plan"].pop("region")
        old["plan"]["muster"]["reach_999"] = old["plan"]["muster"].pop("reach_emergency")
        new = ops.upgrade_state(old, 1, 2, self.defaults(), TEMPLATES)
        self.assertEqual(new["plan"]["region"], "GB")
        self.assertIn("reach_emergency", new["plan"]["muster"])
        self.assertNotIn("reach_999", new["plan"]["muster"])

    def test_first_format_records_the_region_it_was_filled_in_with(self):
        pt = regions.render(data("plan_templates.json"), PACKS["PT"])
        new = ops.upgrade_state({"plan": {"contacts": [], "meeting_points": []}}, 1, 1, self.defaults(), pt)
        self.assertEqual(new["plan"]["region"], "PT")
        self.assertIn("800 506 506", [n["phone"] for n in new["plan"]["numbers"]])


if __name__ == "__main__":
    unittest.main()
