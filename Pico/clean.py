"""Guided boiler cleaning (CLEAN mode, added 2026-12-06).

A multi-day sequence: lower the boiler to the cleaning level, heat for the
descaler, soak, drain, vinegar soak, drain, sanitize (steam), then flush until
the distillate's TDS is low. Steps that need the operator wait for NEXT; timed
steps advance on their own. Cleaning knows nothing about pins: every pass,
step() returns a plan (which outputs it wants) and Pico/main.py applies it
with all the normal interlocks (faults, dry-tank floor, overflow ceilings).

Progress is saved to clean.json, so a reboot resumes at the same step. The
Pico has no real-time clock, so time while it's off isn't counted: a soak can
only run longer, never shorter. Phases that drive outputs come back paused
(everything off) until the operator presses NEXT.
"""
import json
import os

CLEAN_FILE = "clean.json"

DESCALE_TEMP_F = 120        # heat for the descaler (step 2), then heater off
STEAM_TEMP_F = 205          # "steaming" for the sanitize timer (step 7)
HEAT_TIMEOUT_S = 60 * 60    # heater on this long without reaching temp -> fault
DESCALE_SOAK_S = 24 * 3600
VINEGAR_SOAK_S = 12 * 3600
SANITIZE_S = 30 * 60        # counted from the first steaming reading
FLUSH_TDS_PPM = 30          # step 8 ends once TDS-1 stays below this...
FLUSH_CONFIRM_S = 60        # ...for this long
DRAINED_G = 200             # boiler "empty" for the drain steps (= dry-tank floor)
LEVEL_BAND_G = 100          # step 1: refill only if more than this below the level
CONFIRMS = 3                # consecutive passes to confirm a level/temperature
SAVE_EVERY_S = 60           # timer persistence interval (flash wear is negligible)

# phase -> step number (1-8) shown to the operator
STEP = {
    "lower": 1, "filter_out": 1,
    "heat": 2, "descaler": 2,
    "soak": 3,
    "drain": 4,
    "fill": 5, "vinegar": 5,
    "drain2": 6,
    "refill": 7, "steam": 7, "filter_in": 7,
    "flush": 8, "done": 8,
}
# phase -> phase after the operator presses NEXT
ON_NEXT = {
    "filter_out": "heat",       # charcoal filter removed
    "descaler": "soak",         # descaler added, cover back on
    "drain": "fill",            # drained and vacuumed
    "fill": "vinegar",          # filled with 50:50 water/vinegar by hand
    "drain2": "refill",         # drained and vacuumed again
    "filter_in": "flush",       # charcoal filter back, relief valve open
    "done": None,               # relief valve closed -> back to normal START
}
# phases that drive outputs: after a reboot they wait for NEXT before resuming
DRIVES = ("lower", "heat", "refill", "steam", "flush")
TIMERS = {"soak": DESCALE_SOAK_S, "vinegar": VINEGAR_SOAK_S, "steam": SANITIZE_S}


def _off():
    """Plan with every output off."""
    return {"main": False, "refill_to": None, "heater": False,
            "pause_when_full": False, "transfer": False, "suppress_tds1": False,
            "fault": None}


class Cleaning:
    def __init__(self, path=CLEAN_FILE):
        self.path = path
        self.phase = None       # None = not cleaning
        self.left_s = None      # countdown for timed phases
        self.paused = False     # waiting for NEXT after a reboot / re-entry
        self.ready = True       # NEXT accepted (drain steps: only once empty)
        self.error = None       # non-fault problem shown to the operator
        self._heat_s = 0.0      # heater-on time while waiting for a temperature
        self._count = 0         # consecutive passes a condition has held
        self._flush_ok_s = 0.0
        self._steaming = False
        self._unsaved_s = 0.0
        self._load()

    @property
    def active(self):
        return self.phase is not None

    # -- operator actions -----------------------------------------------------
    def start(self):
        """CLEAN pressed. Starts at step 1, or resumes saved progress (paused
        if that phase drives outputs, so nothing turns on unexpectedly)."""
        if self.phase is None:
            self._enter("lower")
        else:
            self.paused = self.phase in DRIVES
            self._save()

    def leave(self):
        """Another command (START/STOP/...) took over: keep the progress; it
        resumes paused if CLEAN is pressed again."""
        if self.phase is not None:
            self.paused = self.phase in DRIVES
            self._save()

    def cancel(self):
        self.phase = None
        self.left_s = None
        self.paused = False
        try:
            os.remove(self.path)
        except OSError:
            pass

    def next(self):
        """NEXT pressed. Returns "done" when the whole sequence finished
        (caller switches to START), True if it advanced, False if ignored."""
        if self.phase is None:
            return False
        if self.paused:
            self.paused = False
            self._save()
            return True
        if self.phase not in ON_NEXT or not self.ready:
            return False
        nxt = ON_NEXT[self.phase]
        if nxt is None:
            self.cancel()
            return "done"
        self._enter(nxt)
        return True

    def skip_timer(self):
        """Bench testing (console only): end the current countdown now. In the
        sanitize step it only works once steaming has started."""
        if self.left_s is not None and (self.phase != "steam" or self._steaming):
            self.left_s = 0

    # -- one control pass -----------------------------------------------------
    def suppresses_tds1(self):
        """Flush step: high TDS-1 is expected and must not latch the fault."""
        return self.phase == "flush" and not self.paused

    def step(self, dt_s, boiler_g, temp_f, tds1_ppm, limits, faulted=False):
        """Advance by dt_s seconds; return the plan for this pass. While a
        fault is latched, phases that drive outputs hold (no heat-timeout or
        level progress is counted); soak timers keep running."""
        plan = _off()
        self.error = None
        self.ready = True
        if self.phase is None or self.paused:
            return plan
        ph = self.phase
        if faulted and ph in DRIVES:
            self._count = 0
            return plan

        if ph == "lower":
            # distill down to the cleaning level (no refill), or fill up to it
            target = limits["clean_level"]
            if boiler_g < target - LEVEL_BAND_G:
                plan.update(main=True, refill_to=target)
                self._count = 0
            elif self._held(boiler_g <= target):
                self._enter("filter_out")
            else:
                # normal production: transfer as usual, pause if collector full
                plan.update(heater=True, pause_when_full=True, transfer=True)

        elif ph == "heat":
            plan["heater"] = self._heat_until(dt_s, temp_f, DESCALE_TEMP_F, plan)
            if self._count >= CONFIRMS:
                self._enter("descaler")
                plan["heater"] = False

        elif ph in ("soak", "vinegar"):
            if self._tick(dt_s):
                self._enter("drain" if ph == "soak" else "drain2")

        elif ph in ("drain", "drain2"):
            self.ready = boiler_g <= DRAINED_G

        elif ph == "refill":
            full = limits["boiler_full"]
            plan.update(main=True, refill_to=full)
            if self._held(boiler_g >= full):
                self._enter("steam")

        elif ph == "steam":
            if not self._steaming:
                plan["heater"] = self._heat_until(dt_s, temp_f, STEAM_TEMP_F, plan)
                if self._count >= CONFIRMS:
                    self._steaming = True
            else:
                plan["heater"] = True
                if temp_f is None:
                    self.error = "no_temp"   # keep heating; the timer just runs
                if self._tick(dt_s):
                    self._enter("filter_in")
                    plan["heater"] = False

        elif ph == "flush":
            # normal distilling with refill; flush water must not reach the
            # reservoir, and high TDS-1 is expected here, so it doesn't latch
            plan.update(main=True, refill_to="normal", heater=True,
                        pause_when_full=True, suppress_tds1=True)
            if tds1_ppm < FLUSH_TDS_PPM:
                self._flush_ok_s += dt_s
            else:
                self._flush_ok_s = 0.0
            if self._flush_ok_s >= FLUSH_CONFIRM_S:
                self._enter("done")
                plan = _off()

        return plan

    def status(self):
        return {"step": STEP[self.phase], "phase": self.phase,
                "left_s": int(self.left_s) if self.left_s is not None else None,
                "wait": self.paused or self.phase in ON_NEXT,
                "ready": self.ready, "paused": self.paused, "err": self.error}

    # -- helpers --------------------------------------------------------------
    def _enter(self, phase):
        self.phase = phase
        self.left_s = TIMERS.get(phase)
        self.paused = False
        self._heat_s = 0.0
        self._count = 0
        self._flush_ok_s = 0.0
        self._steaming = False
        self._save()

    def _held(self, condition):
        self._count = self._count + 1 if condition else 0
        return self._count >= CONFIRMS

    def _heat_until(self, dt_s, temp_f, target_f, plan):
        """Heater request while waiting for target_f; counts confirmations in
        self._count. No reading -> heater off (can't know when to stop)."""
        if temp_f is None:
            self.error = "no_temp"
            self._count = 0
            return False
        if self._held(temp_f >= target_f):
            return False
        self._heat_s += dt_s
        if self._heat_s > HEAT_TIMEOUT_S:
            plan["fault"] = "clean_heat"
            self._heat_s = 0.0      # after ACK, another full timeout
            return False
        return True

    def _tick(self, dt_s):
        """Count down; True when the timer has run out. Saves periodically."""
        self.left_s = max(0, self.left_s - dt_s)
        self._unsaved_s += dt_s
        if self._unsaved_s >= SAVE_EVERY_S:
            self._save()
        return self.left_s <= 0

    def _save(self):
        self._unsaved_s = 0.0
        if self.phase is None:
            return
        try:
            with open(self.path, "w") as f:
                json.dump({"phase": self.phase, "left_s": self.left_s,
                           "steaming": self._steaming}, f)
        except OSError as e:
            print("clean.json save failed:", e)

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
        except (OSError, ValueError):
            return
        phase = d.get("phase")
        if phase not in STEP:
            return
        self.phase = phase
        self.left_s = d.get("left_s")
        if phase in TIMERS and self.left_s is None:
            self.left_s = TIMERS[phase]
        self._steaming = bool(d.get("steaming"))
        self.paused = phase in DRIVES
        print("Cleaning resumed at", phase, "(paused)" if self.paused else "")
