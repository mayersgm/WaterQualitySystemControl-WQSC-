"""Host-side tests for the LEVELS screen logic (ESP-S32CI/settings.py): row
selection, -/+ steps, validation and the SET it sends. LVGL is replaced by a
MagicMock; the label text the screen shows is read back from widgets' change
cache (widgets.set_text records every value it sets)."""
import os
import sys
import unittest
from unittest import mock

_lv = mock.MagicMock()
# every created object must be a distinct mock: widgets' change cache is keyed
# by id(), and a plain MagicMock returns one shared child for every call
for _ctor in ("obj", "label", "button"):
    getattr(_lv, _ctor).side_effect = lambda *a, **k: mock.MagicMock()
sys.modules.setdefault("lvgl", _lv)
# append, not insert(0): ESP-S32CI/main.py must not shadow Pico/main.py
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "ESP-S32CI"))
import widgets as w  # noqa: E402
import settings  # noqa: E402

LIMITS = {"boiler_topoff": 2550, "boiler_full": 2900, "collector_empty": 800,
          "collector_full": 8000,
          "collector_resume": 6000, "reservoir_full": 8000, "reservoir_low": 2500,
          "refill_timeout_s": 200, "clean_level": 1900}


def keys():
    return [r[0] for r in settings.ROWS]


class LevelsTest(unittest.TestCase):
    def setUp(self):
        w.forget_all()
        self.sent = []
        self.s = settings.SettingsScreen(self.sent.append, lambda: None)
        self.s.load(dict(LIMITS))

    def text(self, obj):
        return w._last.get((id(obj), "text"))

    def status(self):
        return self.text(self.s.status)

    def test_first_row_selected_on_open(self):
        self.assertEqual(self.s.sel, 0)

    def test_plus_minus_adjust_only_the_selected_row_by_its_step(self):
        self.s._select(keys().index("reservoir_full"), quiet=True)
        self.s._adj(+1)
        self.s._adj(+1)
        self.assertEqual(self.s.values["reservoir_full"], 8200)      # 100 g steps
        self.s._select(keys().index("boiler_full"), quiet=True)
        self.s._adj(-1)
        self.assertEqual(self.s.values["boiler_full"], 2850)         # 50 g steps
        self.s._select(keys().index("refill_timeout_s"), quiet=True)
        self.s._adj(+1)
        self.assertEqual(self.s.values["refill_timeout_s"], 210)     # 10 s steps
        changed = {k for k in LIMITS if self.s.values[k] != LIMITS[k]}
        self.assertEqual(changed, {"reservoir_full", "boiler_full", "refill_timeout_s"})

    def test_never_below_zero(self):
        self.s._select(keys().index("reservoir_low"), quiet=True)
        for _ in range(40):
            self.s._adj(-1)
        self.assertEqual(self.s.values["reservoir_low"], 0)
        self.assertEqual(self.text(self.s.val_lbls["reservoir_low"]), "off")

    def test_save_sends_every_row_as_one_set(self):
        self.s._select(keys().index("collector_full"), quiet=True)
        self.s._adj(+1)
        self.s._save()
        self.assertEqual(len(self.sent), 1)
        cmd = self.sent[0]
        self.assertTrue(cmd.startswith("SET:"))
        self.assertIn("COLLECTOR_FULL=8100", cmd)
        self.assertEqual(cmd.count("="), len(settings.ROWS))
        self.assertNotIn("CLEAN_LEVEL", cmd)        # set on the CLEAN screen only

    def test_pico_rejection_is_shown_and_edits_revert(self):
        self.s._select(keys().index("reservoir_full"), quiet=True)
        self.s._adj(+1)
        self.s._save()
        err = "Reservoir capacity max 10900 g (overflow at 11000 g)"
        self.s.on_reply({"limits": dict(LIMITS), "ok": False, "err": err})
        self.assertEqual(self.status(), "Rejected: " + err)
        self.assertEqual(self.s.values["reservoir_full"], 8100)      # still editable

    def test_local_problem_disables_save(self):
        self.s._select(keys().index("collector_empty"), quiet=True)
        for _ in range(72):                         # EMPTY 800 -> 8000: within 200 of FULL
            self.s._adj(+1)
        self.assertIn("too close", self.status())
        self.assertEqual(w._last.get((id(self.s.btn_save), "enabled")), False)

    def test_saved_reply_clears_amber(self):
        self.s._adj(+1)
        self.s._save()
        new = dict(LIMITS, boiler_topoff=2600)
        self.s.on_reply({"limits": new, "ok": True, "err": None})
        self.assertEqual(self.status(), "Saved.")
        self.assertEqual(self.s.values, new)


if __name__ == "__main__":
    unittest.main()
