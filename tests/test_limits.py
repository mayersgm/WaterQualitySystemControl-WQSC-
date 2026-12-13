"""Host-side (CPython) tests for Pico/limits.py. Run: python3 -m unittest discover tests"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "Pico"))
from limits import Limits  # noqa: E402

PROD = {
    "boiler_topoff": 3200, "boiler_full": 3600,
    "collector_empty": 300, "collector_full": 10500, "collector_resume": 7875,
    "reservoir_full": 10800, "reservoir_low": 3000,
    "refill_timeout_s": 300, "clean_level": 1900,
}
OVERFLOW = {"boiler": 3700, "collector": 10800, "reservoir": 11000}


class LimitsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "limits.json")

    def tearDown(self):
        self.dir.cleanup()

    def make(self, defaults=PROD, overflow=OVERFLOW):
        return Limits(defaults, overflow, 200, path=self.path)

    def test_defaults_used_without_file(self):
        self.assertEqual(self.make().values, PROD)

    def test_unknown_key_in_defaults_is_ignored(self):
        self.assertEqual(self.make(defaults=dict(PROD, reservoir_min=100)).values, PROD)

    def test_limits_json_without_reservoir_low_gets_the_default(self):
        # limits.json saved by firmware from before reservoir_low was re-added
        import json
        old = {k: v for k, v in PROD.items()
               if k not in ("reservoir_low", "collector_resume")}
        with open(self.path, "w") as f:
            json.dump(dict(old, collector_full=6000), f)
        lim = self.make()
        self.assertEqual(lim["collector_full"], 6000)
        self.assertEqual(lim["reservoir_low"], 3000)
        self.assertEqual(lim["collector_resume"], 4500)   # 75% of the saved FULL

    def test_limits_json_from_before_resume_keeps_the_operator_values(self):
        # the live Pico's limits.json (2026-12-13) has no collector_resume; the
        # fixed 7875 default would not fit a lower FULL and throw the file out
        import json
        old = {k: v for k, v in PROD.items() if k != "collector_resume"}
        with open(self.path, "w") as f:
            json.dump(dict(old, collector_full=8000, boiler_full=3500), f)
        lim = self.make()
        self.assertEqual((lim["collector_full"], lim["boiler_full"]), (8000, 3500))
        self.assertEqual(lim["collector_resume"], 6000)

    def test_resume_must_sit_between_empty_and_full(self):
        lim = self.make()
        self.assertIn("RESUME", lim.update({"collector_resume": 10400}))  # < 200 below FULL
        self.assertIn("RESUME", lim.update({"collector_resume": 400}))    # < 200 above EMPTY
        self.assertEqual(lim["collector_resume"], 7875)
        self.assertIsNone(lim.update({"collector_resume": 9000}))

    def test_reservoir_smaller_than_collector_is_allowed(self):
        # partial transfers (2026-12-02): no need to hold a whole collector
        self.assertIsNone(self.make().update({"reservoir_full": 9000}))

    def test_refill_timeout_is_adjustable(self):
        self.assertIsNone(self.make().update({"refill_timeout_s": 600}))
        self.assertEqual(self.make()["refill_timeout_s"], 600)

    def test_reservoir_low_zero_turns_it_off_and_is_valid(self):
        self.assertIsNone(self.make().update({"reservoir_low": 0}))

    def test_valid_update_applies_and_persists(self):
        self.assertIsNone(self.make().update({"boiler_full": 3400}))
        self.assertEqual(self.make()["boiler_full"], 3400)

    def test_atomic_multi_key_update(self):
        # lowering both is invalid one key at a time (full first), valid together
        lim = self.make()
        self.assertIsNotNone(lim.update({"boiler_full": 3100}))
        self.assertIsNone(lim.update({"boiler_topoff": 2800, "boiler_full": 3100}))
        self.assertEqual((lim["boiler_topoff"], lim["boiler_full"]), (2800, 3100))

    def test_rejections_leave_values_unchanged(self):
        lim = self.make()
        bad = [
            {"boiler_full": 3650},          # within 100g of boiler overflow
            {"boiler_topoff": 3500},        # < 200g below full
            {"boiler_topoff": 150},         # below dry-tank floor
            {"collector_full": 10750},      # within 100g of collector overflow
            {"collector_empty": 10400},     # gap < 200
            {"reservoir_full": 10950},      # within 100g of reservoir overflow
            {"reservoir_low": 10700},       # < 200g below reservoir capacity
            {"reservoir_low": -1},          # negative
            {"refill_timeout_s": 5},        # below the 10 s minimum
            {"refill_timeout_s": 2000},     # above the 1800 s maximum
            {"clean_level": 300},           # below dry-tank floor + 200
            {"clean_level": 3650},          # within 100g of boiler overflow
            {"reservoir_min": 1000},        # unknown key
            {"boiler_full": -5},            # negative
        ]
        for change in bad:
            self.assertIsNotNone(lim.update(change), change)
        self.assertEqual(lim.values, PROD)

    def test_reset_restores_defaults(self):
        lim = self.make()
        lim.update({"collector_full": 6000})
        lim.reset()
        self.assertEqual(self.make().values, PROD)

    def test_stored_values_invalid_for_new_constants_fall_back(self):
        self.make().update({"boiler_full": 3500})
        bench = dict(PROD, boiler_topoff=300, boiler_full=600, clean_level=600)
        lim = self.make(defaults=bench, overflow=dict(OVERFLOW, boiler=900))
        self.assertEqual(lim["boiler_full"], 600)

    def test_invalid_defaults_raise(self):
        with self.assertRaises(ValueError):
            self.make(overflow=dict(OVERFLOW, boiler=900))


if __name__ == "__main__":
    unittest.main()
