"""Runs the Pico's real _control_step against scripted weights (bench limits:
collector_full 500, collector_empty 100, reservoir_full 1000; overflow ceilings from
Pico/main.py's *_OVERFLOW_G bench constants)."""
import os
import tempfile
import unittest

import fake_pico


class ControlTest(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self.dir = tempfile.TemporaryDirectory()
        self.main, self.w = fake_pico.make_controller(self.dir.name)
        # the bench pressure-switch stand-in follows the refill command; keep it
        # "healthy" so the unrelated stuck-solenoid check never trips here
        self.w.cmd = "START"
        self.set(boiler=600, collector=0, reservoir=0)
        # already running and not paused at FULL (as if it had filled from
        # empty); a fresh boot instead decides this from its first reading --
        # see the restart tests
        self.w.collector_paused = False

    def tearDown(self):
        os.chdir(self._cwd)
        self.dir.cleanup()

    def set(self, **grams):
        for name, g in grams.items():
            self.w.scales[name].v = g

    def step(self, n=4):
        m = self.main
        for _ in range(n):
            # healthy pressure switch: blocked when refill closed, flowing when open
            m.PRESSURE_SW.value(0 if self.w.refill_open == m.PRESSURE_SW_ACTIVE_HIGH else 1)
            self.w._control_step()
        return self.w.last_status

    def faults(self):
        return {k for k, v in self.w.last_status["fault"].items() if v}

    # -- transfer moves whatever fits (2026-12-02: equal 3 gal tanks) --
    def test_full_collector_with_full_reservoir_pauses_production(self):
        # no room for a batch (850 + 200 > 1000): STANDBY, nothing moves
        self.set(collector=520, reservoir=850)
        s = self.step()
        self.assertEqual(s["state"], "STANDBY")
        self.assertEqual(s["heater"], 0)
        self.assertEqual(s["valves"]["main"], 0)
        self.assertEqual(s["valves"]["transfer"], 0)

    def test_partial_transfer_when_whole_collector_does_not_fit(self):
        # 520 + 600 = 1120 > 1000: the old rule waited here; now it moves
        # what fits and stops at reservoir FULL with water left behind
        self.set(collector=520, reservoir=600)
        s = self.step()
        self.assertEqual(s["valves"]["transfer"], 1)
        self.assertEqual(s["state"], "STANDBY")      # still paused: collector >= FULL
        self.set(collector=240, reservoir=1000)
        s = self.step()
        self.assertEqual(s["valves"]["transfer"], 0)
        self.assertEqual(self.faults(), set())       # stopping mid-batch isn't a fault

    def test_next_batch_waits_for_room(self):
        self.set(collector=520, reservoir=1000)      # reservoir FULL
        self.assertEqual(self.step()["valves"]["transfer"], 0)
        self.set(reservoir=900)                      # 900 + 200 > 1000: not yet
        self.assertEqual(self.step()["valves"]["transfer"], 0)
        self.set(reservoir=800)                      # room for a batch
        self.assertEqual(self.step()["valves"]["transfer"], 1)

    def test_full_collector_pauses_even_when_it_fits(self):
        # user rule 2026-09-29: collector at/above FULL -> STANDBY whatever the
        # reservoir holds; the transfer drains it meanwhile. Production resumes
        # once the collector is below RESUME (2026-12-13; was: below FULL).
        self.set(collector=520, reservoir=0)
        s = self.step()
        self.assertEqual((s["state"], s["heater"], s["valves"]["main"]), ("STANDBY", 0, 0))
        self.assertEqual(s["valves"]["transfer"], 1)
        self.set(collector=400, reservoir=120)       # below FULL, above RESUME
        s = self.step()
        self.assertEqual((s["state"], s["heater"]), ("STANDBY", 0))
        self.set(collector=250, reservoir=270)       # below RESUME
        s = self.step()
        self.assertEqual((s["state"], s["heater"]), ("RUN", 1))
        self.assertEqual(s["valves"]["transfer"], 1)  # keeps going to EMPTY

    def test_scale_noise_at_full_does_not_cycle_the_heater(self):
        # live system 2026-12-13: the collector reading wobbling around FULL
        # switched distilling on and off. Reservoir full, so nothing transfers.
        self.set(collector=505, reservoir=1000)
        self.assertEqual(self.step()["state"], "STANDBY")
        for g in (495, 505, 490, 510, 480) * 2:
            self.set(collector=g)
            s = self.step()
            self.assertEqual((s["state"], s["heater"], s["valves"]["main"]), ("STANDBY", 0, 0))

    # -- restart: the FULL-pause latch is decided by the first reading --
    def restart(self):
        """Fresh Wqcs on the same fake sensors, as after a flash/power cut."""
        old = self.w
        self.w = self.main.Wqcs()
        self.w.scales, self.w.thermistor, self.w.tds1, self.w.tds2 = (
            old.scales, old.thermistor, old.tds1, old.tds2)
        self.w.cmd = "START"

    def test_restart_between_resume_and_full_starts_paused(self):
        # 2026-12-13 live unit: reflashed with the collector between RESUME and
        # FULL, then START distilled on instead of staying paused
        self.set(collector=400, reservoir=0)        # RESUME 300 < 400 < FULL 500
        self.restart()
        s = self.step()
        self.assertEqual((s["state"], s["heater"], s["valves"]["main"]), ("STANDBY", 0, 0))
        self.assertEqual(s["valves"]["transfer"], 1)   # drains toward RESUME
        self.set(collector=290, reservoir=110)         # below RESUME
        self.assertEqual(self.step()["heater"], 1)

    def test_restart_below_resume_distills(self):
        self.set(collector=250, reservoir=0)
        self.restart()
        s = self.step()
        self.assertEqual((s["state"], s["heater"]), ("RUN", 1))
        self.set(collector=450)                        # filling into the band
        self.assertEqual(self.step()["heater"], 1)     # keeps going until FULL

    def test_paused_collector_keeps_transferring_as_room_appears(self):
        # a partial batch left the collector between RESUME and FULL: it must
        # not wait for reservoir LOW to move more, or the household runs short
        self.set(collector=520, reservoir=900)
        self.step()
        self.set(collector=450, reservoir=750)       # paused, room for a batch
        self.assertEqual(self.step()["valves"]["transfer"], 1)

    def test_production_pauses_if_total_outgrows_capacity_mid_transfer(self):
        # bench case 2026-09-29: transfer running, then the total grew to
        # 1798 g > 1000 g; production kept going because STANDBY was skipped
        # during transfers. Now it pauses; the transfer runs on to FULL.
        self.set(collector=520, reservoir=100)
        self.assertEqual(self.step()["valves"]["transfer"], 1)
        self.set(collector=824, reservoir=974)
        s = self.step()
        self.assertEqual((s["state"], s["heater"], s["valves"]["main"]), ("STANDBY", 0, 0))
        self.assertEqual(s["valves"]["transfer"], 1)
        self.set(reservoir=1000)                     # reservoir FULL ends the transfer
        self.assertEqual(self.step()["valves"]["transfer"], 0)

    def test_nearly_overflowing_collector_always_fits_empty_reservoir(self):
        # bench case 2026-09-29: collector at 860 g never fit the old 800 g
        # capacity even into an empty reservoir -> STANDBY forever. Partial
        # transfers (2026-12-02) can't get stuck this way at all.
        self.set(collector=860, reservoir=20)
        self.assertEqual(self.step()["valves"]["transfer"], 1)

    def test_transfer_runs_until_collector_empty(self):
        self.set(collector=520, reservoir=100)
        self.assertEqual(self.step()["valves"]["transfer"], 1)
        self.set(collector=300, reservoir=320)       # pumping: still open
        self.assertEqual(self.step()["valves"]["transfer"], 1)
        self.set(collector=80, reservoir=540)
        self.assertEqual(self.step()["valves"]["transfer"], 0)
        self.assertEqual(self.faults(), set())       # a normal transfer isn't a leak

    # -- stall check: pumped transfer open but the collector isn't dropping --
    def test_transfer_that_does_not_flow_faults_and_closes(self):
        clock = self.main.time
        self.set(collector=520, reservoir=100)
        self.assertEqual(self.step()["valves"]["transfer"], 1)
        clock.now += self.main.TRANSFER_STALL_S * 1000 + 1   # pump dead: no drop
        s = self.step()
        self.assertIn("transfer_stall", self.faults())
        self.assertEqual((s["valves"]["transfer"], s["heater"], s["state"]), (0, 0, "FAULT"))

    def test_slow_but_steady_transfer_does_not_stall(self):
        clock = self.main.time
        self.set(collector=800, reservoir=100)
        self.step()
        for g in (690, 580, 470, 360, 250):          # 110 g per window: progressing
            clock.now += self.main.TRANSFER_STALL_S * 1000 - 1000
            self.set(collector=g)
            self.assertEqual(self.step()["valves"]["transfer"], 1)
        self.assertNotIn("transfer_stall", self.faults())

    def test_stall_check_disarmed_while_valve_closed(self):
        clock = self.main.time
        self.set(collector=300, reservoir=400)       # below FULL, reservoir above LOW: no transfer
        self.step()
        clock.now += self.main.TRANSFER_STALL_S * 1000 * 3
        self.step()
        self.assertNotIn("transfer_stall", self.faults())

    def test_ack_after_stall_rearms_from_now(self):
        clock = self.main.time
        self.set(collector=520, reservoir=100)
        self.step()
        clock.now += self.main.TRANSFER_STALL_S * 1000 + 1
        self.step()
        self.w._handle_command("ACK")
        s = self.step()                              # transfer reopens, fresh window
        self.assertNotIn("transfer_stall", self.faults())
        self.assertEqual(s["valves"]["transfer"], 1)

    # -- overflow faults (valve stuck closed / open) --
    def test_collector_overflow_stops_distillation(self):
        self.set(collector=self.main.COLLECTOR_OVERFLOW_G + 50, reservoir=1000)
        s = self.step()
        self.assertIn("collector_overflow", self.faults())
        self.assertEqual((s["heater"], s["valves"]["main"], s["state"]), (0, 0, "FAULT"))

    def test_reservoir_overflow_stops_distillation_and_blocks_transfer(self):
        self.set(collector=520, reservoir=self.main.RESERVOIR_OVERFLOW_G + 50)
        s = self.step()
        self.assertIn("reservoir_overflow", self.faults())
        self.assertEqual((s["heater"], s["valves"]["transfer"]), (0, 0))

    # -- leak detection (no timing) --
    def test_closed_valve_leak_detected(self):
        self.set(collector=450, reservoir=400)       # not full, reservoir above LOW: valve stays closed
        self.step()
        self.set(collector=100, reservoir=740)       # water moved anyway
        s = self.step()
        self.assertIn("transfer_leak", self.faults())
        self.assertEqual((s["heater"], s["valves"]["transfer"]), (0, 0))

    def test_lifting_collector_jar_is_not_a_leak(self):
        self.set(collector=450, reservoir=400)
        self.step()
        self.set(collector=0)                        # jar lifted, reservoir unchanged
        self.step()
        self.assertNotIn("transfer_leak", self.faults())

    def test_ack_rearms_leak_check_from_current_weights(self):
        self.set(collector=450, reservoir=400)
        self.step()
        self.set(collector=100, reservoir=740)
        self.step()
        self.w._handle_command("ACK")
        self.step()
        self.assertNotIn("transfer_leak", self.faults())

    # -- contaminated distillate must not reach the reservoir --
    def test_tds1_fault_blocks_transfer(self):
        self.w.tds1.v = 80
        self.set(collector=520, reservoir=100)
        s = self.step()
        self.assertIn("tds1", self.faults())
        self.assertEqual(s["valves"]["transfer"], 0)

    # -- reservoir LOW: early transfer before the collector is FULL --
    def test_reservoir_low_starts_transfer_before_collector_full(self):
        self.set(collector=300, reservoir=100)       # 300 = EMPTY 100 + 200 batch
        s = self.step()
        self.assertEqual(s["valves"]["transfer"], 1)
        self.assertNotEqual(s["state"], "STANDBY")   # production carries on
        self.set(collector=100, reservoir=300)       # drained to EMPTY
        s = self.step()
        self.assertEqual(s["valves"]["transfer"], 0)

    def test_reservoir_low_needs_a_useful_batch(self):
        self.set(collector=290, reservoir=100)       # under EMPTY + 200
        self.assertEqual(self.step()["valves"]["transfer"], 0)

    def test_early_transfer_moves_what_fits(self):
        self.w.limits.update({"reservoir_low": 800})
        self.set(collector=450, reservoir=700)       # 1150 > 1000, but room for a batch
        self.assertEqual(self.step()["valves"]["transfer"], 1)
        self.set(collector=150, reservoir=1000)      # reservoir FULL ends it
        self.assertEqual(self.step()["valves"]["transfer"], 0)

    def test_reservoir_low_zero_is_off(self):
        self.w.limits.update({"reservoir_low": 0})
        self.set(collector=450, reservoir=0)
        self.assertEqual(self.step()["valves"]["transfer"], 0)

    def test_reservoir_low_blocked_by_tds1_fault(self):
        self.set(collector=300, reservoir=100)
        self.w.tds1.v = 999
        self.assertEqual(self.step()["valves"]["transfer"], 0)

    # -- refill timeout: operator-adjustable (2026-12-03) --
    def start_stuck_refill(self):
        """Boiler below topoff and never filling: refill opens and stays open."""
        self.main.time.now = 0
        self.set(boiler=250, collector=0, reservoir=1000)
        s = self.tick(False, self.main.DEBOUNCE_CONFIRMS)   # flowing: switch healthy
        self.assertEqual(s["valves"]["refill"], 1)

    def test_refill_timeout_uses_the_operator_setting(self):
        self.assertIsNone(self.w.limits.update({"refill_timeout_s": 20}))
        self.start_stuck_refill()
        self.tick(False, 19)
        self.assertNotIn("refill_timeout", self.faults())
        self.tick(False, 3)
        self.assertIn("refill_timeout", self.faults())

    def test_longer_refill_timeout_allows_a_slow_refill(self):
        self.assertIsNone(self.w.limits.update({"refill_timeout_s": 600}))
        self.start_stuck_refill()
        self.tick(False, 400)
        self.assertNotIn("refill_timeout", self.faults())

    # -- stuck-solenoid check: settle window + debounce (2026-12-01 bench) --
    def tick(self, pressure, n=1):
        """n 1-second control passes with the pressure switch forced."""
        m = self.main
        for _ in range(n):
            m.PRESSURE_SW.value(1 if pressure == m.PRESSURE_SW_ACTIVE_HIGH else 0)
            self.w._control_step()
            m.time.now += 1000
        return self.w.last_status

    def test_slow_pressure_build_after_start_is_not_stuck(self):
        # boiler full: main opens, refill stays closed; pressure takes 2 s
        self.main.time.now = 0
        self.set(boiler=600, collector=0, reservoir=0)
        self.tick(False, 2)
        self.tick(True, 30)
        self.assertNotIn("valve_stuck", self.faults())

    def test_no_pressure_inside_settle_window_is_ignored(self):
        self.main.time.now = 0
        self.set(boiler=600, collector=0, reservoir=0)
        self.tick(False, self.main.VALVE_SETTLE_S)
        self.assertNotIn("valve_stuck", self.faults())

    def test_brief_dropout_after_settle_is_not_stuck(self):
        self.main.time.now = 0
        self.set(boiler=600, collector=0, reservoir=0)
        self.tick(True, self.main.VALVE_SETTLE_S + 2)
        self.tick(False, self.main.STUCK_CONFIRMS - 1)
        self.tick(True, 5)
        self.assertNotIn("valve_stuck", self.faults())

    def test_refill_stuck_open_latches_after_settle(self):
        self.main.time.now = 0
        self.set(boiler=600, collector=0, reservoir=0)
        self.tick(False, self.main.VALVE_SETTLE_S + self.main.STUCK_CONFIRMS + 1)
        self.assertIn("valve_stuck", self.faults())
        self.assertEqual(self.outputs(), [0, 0, 0, 0])

    def test_refill_stuck_closed_latches_after_settle(self):
        # boiler below topoff: refill commanded open, but the line stays blocked
        self.main.time.now = 0
        self.set(boiler=250, collector=0, reservoir=0)
        s = self.tick(True, self.main.DEBOUNCE_CONFIRMS)   # topoff debounce
        self.assertEqual(s["valves"]["refill"], 1)
        self.assertNotIn("valve_stuck", self.faults())
        self.tick(True, self.main.VALVE_SETTLE_S + self.main.STUCK_CONFIRMS)
        self.assertIn("valve_stuck", self.faults())

    # -- a dead or stuck control loop must fail safe (2026-10-01 incident) --
    def heat(self):
        """Running with the heater on, as in the incident."""
        self.set(boiler=600, collector=0, reservoir=0)
        s = self.step()
        self.assertEqual(s["heater"], 1)
        return s

    def outputs(self):
        m = self.main
        return [p.value() for p in (m.MAIN_VALVE, m.REFILL_VALVE, m.TRANSFER_VALVE, m.BOILER_RELAY)]

    def test_exception_in_control_step_fails_safe(self):
        self.heat()
        def boom():
            raise MemoryError("simulated")
        self.w._control_step = boom
        self.w.loop_once()                      # must not raise
        self.assertEqual(self.outputs(), [0, 0, 0, 0])
        self.assertTrue(self.w.faults["controller"])
        self.assertEqual(self.w.last_status["heater"], 0)
        self.assertEqual(self.w.last_status["state"], "FAULT")
        self.assertTrue(self.w.last_status["fault"]["controller"])

    def test_exception_in_command_handling_fails_safe(self):
        self.heat()
        self.w._handle_command = lambda line: 1 / 0
        self.w.queue_command("START")
        self.w.loop_once()
        self.assertEqual(self.outputs(), [0, 0, 0, 0])
        self.assertTrue(self.w.faults["controller"])

    def test_stalled_loop_forces_outputs_off_and_silences_status(self):
        self.heat()
        clock = self.main.time
        self.w.loop_once()
        self.assertTrue(self.w.supervise(clock.ticks_ms()))
        clock.now += self.main.STALL_MS + 1      # core 0 stuck in a sensor read
        self.assertFalse(self.w.supervise(clock.ticks_ms()))
        self.assertEqual(self.outputs(), [0, 0, 0, 0])

    def test_recovered_loop_latches_fault_until_ack(self):
        self.heat()
        clock = self.main.time
        clock.now += self.main.STALL_MS + 1
        self.w.supervise(clock.ticks_ms())
        self.w.loop_once()                       # core 0 comes back
        self.assertTrue(self.w.supervise(clock.ticks_ms()))
        self.assertIn("controller", self.faults())
        self.assertEqual(self.w.last_status["heater"], 0)   # any fault stops distillation
        self.w.queue_command("ACK")
        self.w.loop_once()
        self.w.loop_once()
        self.assertNotIn("controller", self.faults())
        self.assertEqual(self.w.last_status["heater"], 1)

    def break_scale(self, name="boiler"):
        good = self.w.scales[name]

        class Dead:
            def read_grams(self):
                raise OSError("HX711 not ready")
        self.w.scales[name] = Dead()
        return good

    def test_sensor_glitch_publishes_safe_status_without_latching(self):
        self.heat()
        good = self.break_scale()
        s = self.step(1)
        self.assertEqual(self.outputs(), [0, 0, 0, 0])
        self.assertEqual((s["heater"], s["state"]), (0, "FAULT"))   # not the stale "heater 1"
        self.assertIn("HX711", s["error"])
        self.assertEqual(self.faults(), set())
        self.w.scales["boiler"] = good                            # glitch over
        s = self.step()
        self.assertEqual((s["heater"], s["state"]), (1, "RUN"))
        self.assertNotIn("error", s)

    def test_persistent_sensor_failure_latches_fault(self):
        self.heat()
        good = self.break_scale("reservoir")
        self.step(self.main.SENSOR_FAIL_PASSES - 1)
        self.assertEqual(self.faults(), set())
        self.step(1)
        self.assertEqual(self.faults(), {"sensor"})
        self.w.scales["reservoir"] = good
        self.assertEqual(self.step()["heater"], 0)                # latched until ACK

    def test_status_reports_every_fault_key(self):
        self.assertEqual(set(self.step()["fault"]), set(self.main.FAULT_KEYS))


if __name__ == "__main__":
    unittest.main()
