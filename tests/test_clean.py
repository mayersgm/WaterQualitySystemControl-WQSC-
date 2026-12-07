"""CLEAN mode (Pico/clean.py) driven through the Pico's real _control_step,
one simulated second per pass (bench limits: boiler_full 600, dry floor 200,
cleaning level 1900)."""
import os
import tempfile
import unittest

import fake_pico


class CleanTest(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self.dir = tempfile.TemporaryDirectory()
        self.main, self.w = fake_pico.make_controller(self.dir.name)
        self.main.time.now = 0
        self.w.thermistor.v = 70.0
        self.set(boiler=2500, collector=0, reservoir=0)

    def tearDown(self):
        os.chdir(self._cwd)
        self.dir.cleanup()

    # -- helpers --
    def set(self, **grams):
        for name, g in grams.items():
            self.w.scales[name].v = g

    def tick(self, n=1):
        m = self.main
        for _ in range(n):
            # healthy pressure switch: blocked when refill closed, flowing when open
            m.PRESSURE_SW.value(0 if self.w.refill_open == m.PRESSURE_SW_ACTIVE_HIGH else 1)
            self.w.loop_once()
            m.time.now += 1000
        return self.w.last_status

    def cmd(self, line):
        self.w.queue_command(line)
        return self.tick()

    def phase(self):
        return self.w.cleaning.phase

    def outputs(self, s):
        return (s["valves"]["main"], s["valves"]["refill"], s["valves"]["transfer"], s["heater"])

    def to_phase(self, phase):
        """Jump straight to a phase (as if the earlier steps were done)."""
        self.cmd("CLEAN")
        self.w.cleaning._enter(phase)
        return self.tick()

    # -- step 1: lower to the cleaning level --
    def test_clean_distills_down_without_refilling(self):
        s = self.cmd("CLEAN")
        self.assertEqual((s["cmd"], s["state"]), ("CLEAN", "CLEAN"))
        self.assertEqual(s["clean"]["step"], 1)
        s = self.tick(3)
        self.assertEqual(self.outputs(s), (0, 0, 0, 1))       # heating, no refill

    def test_clean_fills_up_to_level_when_below(self):
        self.set(boiler=1000)
        self.cmd("CLEAN")
        s = self.tick(5)
        self.assertEqual((s["valves"]["main"], s["valves"]["refill"]), (1, 1))
        self.set(boiler=1900)
        s = self.tick(4)
        self.assertEqual(s["valves"]["refill"], 0)
        self.assertEqual(self.phase(), "filter_out")

    def test_reaching_level_waits_for_filter_removal(self):
        self.cmd("CLEAN")
        self.set(boiler=1880)
        s = self.tick(4)
        self.assertEqual(self.phase(), "filter_out")
        self.assertTrue(s["clean"]["wait"])
        self.assertEqual(self.outputs(s), (0, 0, 0, 0))

    def test_step1_still_transfers_normal_water(self):
        self.set(collector=520, reservoir=0)
        s = self.cmd("CLEAN")
        s = self.tick(3)
        self.assertEqual(s["valves"]["transfer"], 1)

    # -- step 2: heat for the descaler --
    def test_heat_to_120_then_off(self):
        self.to_phase("heat")
        self.set(boiler=1900)
        self.w.thermistor.v = 100.0
        s = self.tick(2)
        self.assertEqual(s["heater"], 1)
        self.w.thermistor.v = 121.0
        s = self.tick(4)
        self.assertEqual(self.phase(), "descaler")
        self.assertEqual(s["heater"], 0)

    def test_no_temperature_reading_keeps_heater_off(self):
        self.to_phase("heat")
        self.set(boiler=1900)
        self.w.thermistor.v = None
        s = self.tick(3)
        self.assertEqual(s["heater"], 0)
        self.assertEqual(s["clean"]["err"], "no_temp")
        self.assertEqual(self.phase(), "heat")

    def test_heat_that_never_reaches_temp_faults(self):
        self.to_phase("heat")
        self.set(boiler=1900)
        self.w.thermistor.v = 90.0
        self.tick(3700)                             # > 60 min
        self.assertIn("clean_heat", {k for k, v in self.w.faults.items() if v})
        self.assertEqual(self.w.last_status["heater"], 0)

    def test_time_spent_faulted_does_not_count_toward_heat_timeout(self):
        self.to_phase("heat")
        self.set(boiler=1900)
        self.w.thermistor.v = 90.0
        self.w.faults["sensor"] = True              # heater forced off ~58 min
        self.tick(3500)
        self.cmd("ACK")
        s = self.tick(200)                          # 3700 s total, but only 200 s heating
        self.assertNotIn("clean_heat", {k for k, v in self.w.faults.items() if v})
        self.assertEqual(s["heater"], 1)

    def test_heater_never_below_dry_floor(self):
        self.to_phase("heat")
        self.set(boiler=150)
        self.w.thermistor.v = 90.0
        self.assertEqual(self.tick(3)["heater"], 0)

    # -- steps 3-6: soaks and drains --
    def test_descaler_next_starts_24h_soak_with_everything_off(self):
        self.to_phase("descaler")
        s = self.cmd("CLEAN:NEXT")
        self.assertEqual(self.phase(), "soak")
        self.assertEqual(self.outputs(s), (0, 0, 0, 0))
        self.assertGreater(s["clean"]["left_s"], 24 * 3600 - 10)

    def test_soak_timer_runs_out_into_drain(self):
        self.to_phase("soak")
        self.w.cleaning.left_s = 3
        self.tick(5)
        self.assertEqual(self.phase(), "drain")

    def test_stalled_loop_cannot_fast_forward_a_soak(self):
        self.to_phase("soak")
        left = self.w.cleaning.left_s
        self.main.time.now += 3600 * 1000          # one pass after a 1 h gap
        self.tick()
        self.assertGreater(self.w.cleaning.left_s, left - 15)

    def test_skip_ends_a_soak_for_bench_testing(self):
        self.to_phase("soak")
        self.cmd("CLEAN:SKIP")
        self.tick()
        self.assertEqual(self.phase(), "drain")

    def test_skip_does_not_cut_short_the_warm_up_before_steaming(self):
        self.to_phase("steam")
        self.set(boiler=600)
        self.w.thermistor.v = 150.0
        self.cmd("CLEAN:SKIP")
        self.tick(3)
        self.assertEqual(self.phase(), "steam")

    def test_drain_next_only_once_boiler_empty(self):
        self.to_phase("drain")
        self.set(boiler=900)
        s = self.cmd("CLEAN:NEXT")
        self.assertEqual(self.phase(), "drain")
        self.assertFalse(s["clean"]["ready"])
        self.set(boiler=50)
        self.tick()
        self.cmd("CLEAN:NEXT")
        self.assertEqual(self.phase(), "fill")

    def test_vinegar_fill_is_by_hand_then_12h_soak(self):
        self.to_phase("fill")
        s = self.tick(3)
        self.assertEqual(self.outputs(s), (0, 0, 0, 0))   # no automatic fill
        s = self.cmd("CLEAN:NEXT")
        self.assertEqual(self.phase(), "vinegar")
        self.assertGreater(s["clean"]["left_s"], 12 * 3600 - 10)

    # -- step 7: refill and sanitize --
    def test_refill_then_steam_30_min_from_first_steaming(self):
        self.to_phase("refill")
        self.set(boiler=100)
        s = self.tick(3)
        self.assertEqual((s["valves"]["main"], s["valves"]["refill"]), (1, 1))
        self.set(boiler=600)                        # bench boiler_full
        self.tick(4)
        self.assertEqual(self.phase(), "steam")
        self.w.thermistor.v = 150.0
        s = self.tick(600)                          # warming: timer not started
        self.assertEqual(s["heater"], 1)
        self.assertEqual(s["clean"]["left_s"], 30 * 60)
        self.w.thermistor.v = 210.0
        self.tick(3 + 30 * 60 - 5)
        self.assertEqual(self.phase(), "steam")
        s = self.tick(10)
        self.assertEqual(self.phase(), "filter_in")
        self.assertEqual(s["heater"], 0)

    def test_sanitize_water_never_transfers(self):
        self.to_phase("steam")
        self.set(boiler=600, collector=520, reservoir=0)
        self.w.thermistor.v = 210.0
        self.assertEqual(self.tick(5)["valves"]["transfer"], 0)

    # -- step 8: flush until TDS-1 is low --
    def test_flush_ignores_high_tds_and_blocks_transfer(self):
        self.to_phase("flush")
        self.set(boiler=600, collector=520, reservoir=0)
        self.w.tds1.v = 80.0
        s = self.tick(10)
        self.assertNotIn("tds1", {k for k, v in self.w.faults.items() if v})
        self.assertEqual(s["valves"]["transfer"], 0)

    def test_flush_ends_after_60s_below_30ppm_then_next_resumes_start(self):
        self.to_phase("flush")
        self.set(boiler=600)
        self.w.tds1.v = 25.0
        self.tick(30)
        self.w.tds1.v = 35.0                        # blip resets the 60 s
        self.tick()
        self.w.tds1.v = 25.0
        self.tick(55)
        self.assertEqual(self.phase(), "flush")
        s = self.tick(10)
        self.assertEqual(self.phase(), "done")
        self.assertEqual(s["heater"], 0)
        s = self.cmd("CLEAN:NEXT")
        self.assertEqual(s["cmd"], "START")
        self.assertIsNone(self.phase())
        self.assertFalse(os.path.exists("clean.json"))

    # -- progress survives reboots and other commands --
    def reboot(self):
        w = self.main.Wqcs()
        w.scales, w.thermistor, w.tds1, w.tds2 = (
            self.w.scales, self.w.thermistor, self.w.tds1, self.w.tds2)
        self.w = w

    def test_reboot_mid_soak_continues_the_timer(self):
        self.to_phase("soak")
        self.w.cleaning.left_s = 5000
        self.w.cleaning._save()
        self.reboot()
        s = self.tick(2)
        self.assertEqual((s["cmd"], self.phase()), ("CLEAN", "soak"))
        self.assertFalse(s["clean"]["paused"])
        self.assertLess(s["clean"]["left_s"], 5000)

    def test_reboot_while_heating_waits_for_next(self):
        self.to_phase("heat")
        self.set(boiler=1900)
        self.w.thermistor.v = 90.0
        self.reboot()
        s = self.tick(3)
        self.assertTrue(s["clean"]["paused"])
        self.assertEqual(s["heater"], 0)
        self.cmd("CLEAN:NEXT")
        self.assertEqual(self.tick(2)["heater"], 1)

    def test_stop_keeps_progress_and_clean_resumes_paused(self):
        self.to_phase("steam")
        s = self.cmd("STOP")
        self.assertEqual(s["state"], "STOPPED")
        s = self.cmd("CLEAN")
        self.assertEqual(self.phase(), "steam")
        self.assertTrue(s["clean"]["paused"])

    def test_cancel_discards_progress(self):
        self.to_phase("soak")
        s = self.cmd("CLEAN:CANCEL")
        self.assertEqual(s["state"], "STOPPED")
        self.assertIsNone(self.phase())
        self.assertFalse(os.path.exists("clean.json"))
        self.assertEqual(self.cmd("CLEAN").get("clean", {}).get("phase"), "lower")

    def test_next_outside_cleaning_is_ignored(self):
        s = self.cmd("CLEAN:NEXT")
        self.assertEqual(s["cmd"], "STOP")

    def test_reset_reports_stopped_not_idle(self):
        self.assertEqual(self.cmd("RESET")["state"], "STOPPED")


if __name__ == "__main__":
    unittest.main()
