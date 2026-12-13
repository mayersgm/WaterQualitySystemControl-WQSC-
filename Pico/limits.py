"""Operator-adjustable vessel water-level limits (grams, post-tare), plus the
boiler refill timeout (seconds), which depends on the supply pressure.

Only fill/drain setpoints are adjustable here. The hard safety limits (each
vessel's overflow ceiling, the dry-tank heater floor) are fixed constants
passed in by the caller and are never operator-settable; every change is
validated against them before it is applied or persisted.

reservoir_full doubles as the reservoir's usable capacity: a transfer stops
there (moving whatever fits) and the next one waits until there's room again
(see Pico/main.py).

reservoir_low is an extra, earlier transfer trigger: once the reservoir drops
below it, a transfer may start before the collector is FULL (as long as the
collector holds a useful batch). It never blocks a transfer,
so it can't recreate the gap the old reservoir LOW gate had (removed
2026-09-29). 0 turns it off.
"""
import json

KEYS = (
    "boiler_topoff",    # refill turns on below this
    "boiler_full",      # refill turns off at/above this
    "collector_empty",  # transfer stops at/below this
    "collector_full",   # transfer may start at/above this; distilling pauses here
    "collector_resume",  # distilling resumes below this after FULL paused it
    "reservoir_full",   # usable reservoir capacity; transfer stops at/above this
    "reservoir_low",    # transfer may start early below this (0 = off)
    "refill_timeout_s",  # seconds; a refill still running after this faults
    "clean_level",      # CLEAN mode: boiler level for descaling (just above the scale line)
)

MIN_GAP_G = 200         # minimum hysteresis between paired on/off setpoints
OVERFLOW_MARGIN_G = 100  # every FULL must stay this far below its overflow ceiling
# Refill timeout bounds. It only catches a refill that never finishes (supply
# off/low, valve not opening); overfilling is caught by the fixed boiler
# overflow ceiling regardless, so a long timeout is not an overfill risk.
REFILL_TIMEOUT_MIN_S = 10   # short enough for the bench timeout test
REFILL_TIMEOUT_MAX_S = 1800

# Rejection reasons are shown to the operator on the HMI, so they use the
# HMI's names for each setting and state the allowed value.
FULL_NAMES = {"boiler": "Boiler FULL", "collector": "Collector FULL",
              "reservoir": "Reservoir capacity"}


class Limits:
    def __init__(self, defaults, overflow, dry_floor_g, path="limits.json"):
        """overflow: {"boiler": g, "collector": g, "reservoir": g} fixed ceilings."""
        self.defaults = {k: defaults[k] for k in KEYS}
        self.overflow = overflow
        self.dry_floor_g = dry_floor_g
        self.path = path
        err = self.validate(self.defaults)
        if err:
            raise ValueError("default limits invalid: " + err)
        self.values = dict(self.defaults)
        self._load()

    def __getitem__(self, key):
        return self.values[key]

    def validate(self, v):
        """Return None if the full set `v` is safe, else a short reason."""
        for k in KEYS:
            if k not in v:
                return "missing " + k
            if not isinstance(v[k], (int, float)) or v[k] < 0:
                return k + " must be a non-negative number"
        if not REFILL_TIMEOUT_MIN_S <= v["refill_timeout_s"] <= REFILL_TIMEOUT_MAX_S:
            return "Refill timeout must be %d-%d s" % (REFILL_TIMEOUT_MIN_S, REFILL_TIMEOUT_MAX_S)
        lo, hi = self.dry_floor_g + MIN_GAP_G, self.overflow["boiler"] - OVERFLOW_MARGIN_G
        if not lo <= v["clean_level"] <= hi:
            return "Cleaning level must be %d-%d g" % (lo, hi)
        if v["boiler_topoff"] < self.dry_floor_g:
            return "Boiler refill level min %d g (dry-tank floor)" % self.dry_floor_g
        if v["boiler_topoff"] + MIN_GAP_G > v["boiler_full"]:
            return "Boiler FULL must be %d g above the refill level" % MIN_GAP_G
        if v["collector_empty"] + MIN_GAP_G > v["collector_full"]:
            return "Collector FULL must be %d g above EMPTY" % MIN_GAP_G
        # RESUME must sit above EMPTY, or a transfer (which stops at EMPTY)
        # could leave the collector above RESUME and production paused for good
        if v["collector_empty"] + MIN_GAP_G > v["collector_resume"]:
            return "Collector RESUME must be %d g above EMPTY" % MIN_GAP_G
        if v["collector_resume"] + MIN_GAP_G > v["collector_full"]:
            return "Collector FULL must be %d g above RESUME" % MIN_GAP_G
        if v["reservoir_low"] and v["reservoir_low"] + MIN_GAP_G > v["reservoir_full"]:
            return "Reservoir capacity must be %d g above LOW" % MIN_GAP_G
        for vessel in ("boiler", "collector", "reservoir"):
            ceiling = self.overflow[vessel] - OVERFLOW_MARGIN_G
            if v[vessel + "_full"] > ceiling:
                return "%s max %d g (overflow at %d g)" % (
                    FULL_NAMES[vessel], ceiling, self.overflow[vessel])
        return None

    def update(self, changes):
        """Apply {key: grams} atomically if the resulting set is valid.
        Returns None on success (and persists), else the rejection reason."""
        for k in changes:
            if k not in KEYS:
                return "unknown key " + k
        proposed = dict(self.values)
        proposed.update(changes)
        err = self.validate(proposed)
        if err:
            return err
        self.values = proposed
        self._save()
        return None

    def reset(self):
        self.values = dict(self.defaults)
        self._save()

    def _load(self):
        try:
            with open(self.path) as f:
                stored = json.load(f)
        except (OSError, ValueError):
            return
        merged = dict(self.defaults)
        merged.update({k: stored[k] for k in KEYS if k in stored})
        if "collector_resume" not in stored:
            # saved before RESUME existed (2026-12-13): 75% of the saved FULL,
            # so the operator's other levels aren't thrown out for a default
            # that doesn't fit them
            merged["collector_resume"] = round(merged["collector_full"] * 0.75 / 25) * 25
        err = self.validate(merged)
        if err:
            # e.g. the fixed safety constants changed since this was saved
            print("limits.json ignored (%s); using defaults" % err)
            return
        self.values = merged
        print("Limits loaded:", self.values)

    def _save(self):
        with open(self.path, "w") as f:
            json.dump(self.values, f)
