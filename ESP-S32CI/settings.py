"""Water-level settings screen: operator-adjustable fill/drain setpoints,
plus the boiler refill timeout (seconds; depends on the supply pressure).

Edits are local until Save, which sends every value as one atomic SET so
the Pico validates them as a set. The Pico is the authority (it also enforces
the overflow ceiling / dry-tank floor it doesn't share); the ordering check
here just stops obviously invalid edits before they're sent.
"""
import lvgl as lv
import widgets as w

MIN_GAP_G = 200  # mirrors Pico/limits.py
REFILL_TIMEOUT_MIN_S, REFILL_TIMEOUT_MAX_S = 10, 1800  # mirrors Pico/limits.py

# key, label, vessel (None = not a weight), step (g, or s for the timeout)
ROWS = (
    ("boiler_topoff", "Boiler refill below", "boiler", 50),
    ("boiler_full", "Boiler FULL", "boiler", 50),
    ("collector_empty", "Collector EMPTY", "collector", 100),
    ("collector_full", "Collector FULL", "collector", 100),
    # after FULL pauses distilling, it resumes only below this
    ("collector_resume", "Collector RESUME", "collector", 100),
    # transfers stop here; the next starts once there's room for a batch
    ("reservoir_full", "Reservoir capacity", "reservoir", 100),
    # below this a transfer may start before the collector is FULL; 0 = off
    ("reservoir_low", "Reservoir LOW", "reservoir", 100),
    # a refill still running after this latches REFILL T/O
    ("refill_timeout_s", "Refill timeout", None, 10),
)
PAIRS = (("boiler_topoff", "boiler_full"), ("collector_empty", "collector_full"),
         ("collector_empty", "collector_resume"), ("collector_resume", "collector_full"),
         ("reservoir_low", "reservoir_full"))
OFF_WHEN_ZERO = ("reservoir_low",)


class SettingsScreen:
    def __init__(self, on_command, on_back):
        self.on_command = on_command
        self.scr = w.screen()
        self.values = None
        self.saved = None
        self.pending = False  # a SET / RESET_LIMITS is awaiting the Pico's reply

        # Defaults/Save live in the header. Rows are tapped to select them and
        # one large -/+ pair at the bottom adjusts the selected row: 14 per-row
        # buttons (each with three callbacks) needed so much LVGL memory that a
        # Save on this screen could crash the display (MemoryError, 2026-12-08).
        head = w.box(self.scr, 0, 0, 320, 30, w.PANEL, radius=0)
        w.button(head, lv.SYMBOL.LEFT + " Back", on_back, 2, 2, 62, 26, w.GREY, w.FONT_S)
        w.label(head, "LEVELS", w.FONT_M).align(lv.ALIGN.LEFT_MID, 72, 0)
        w.button(head, "Defaults", self._defaults, 160, 2, 74, 26, w.GREY, w.FONT_S,
                 tone=w.TONE_CMD)
        self.btn_save = w.button(head, lv.SYMBOL.SAVE + " Save", self._save,
                                 238, 2, 80, 26, w.GREEN, w.FONT_S, tone=w.TONE_CMD)

        self.rows = []
        self.val_lbls = {}
        for i, (key, text, vessel, step) in enumerate(ROWS):
            row = w.box(self.scr, 0, 32 + i * 20, 320, 20, w.BG, radius=0)
            row.add_flag(lv.obj.FLAG.CLICKABLE)
            row.add_event_cb(lambda e, i=i: self._select(i), lv.EVENT.CLICKED, None)
            w.label(row, text, color=w.MUTED).set_pos(8, 3)
            lbl = w.label(row, "--", w.FONT_M)
            lbl.set_pos(150, 1)
            self.val_lbls[key] = lbl
            self.rows.append(row)
        self.sel = 0

        # bottom: - [message, up to 3 lines] +
        for sym, sign, x in ((lv.SYMBOL.MINUS, -1, 2), (lv.SYMBOL.PLUS, 1, 246)):
            b = w.button(self.scr, sym, lambda sign=sign: self._adj(sign), x, 196, 72, 42,
                         w.PANEL, w.FONT_M, tone=w.TONE_ADJ)
            b.add_event_cb(lambda e, sign=sign: self._adj(sign),
                           lv.EVENT.LONG_PRESSED_REPEAT, None)
        self.status = w.label(self.scr, "", color=w.MUTED)
        self.status.set_width(164)
        self.status.set_pos(78, 197)
        w.set_enabled(self.btn_save, False)
        w.set_text(self.status, "Waiting for Pico limits...")
        self._select(0, quiet=True)

    def _select(self, i, quiet=False):
        if not quiet and w.on_press:
            w.on_press(w.TONE_NAV)
        self.sel = i
        for j, row in enumerate(self.rows):
            w.set_bg(row, w.PANEL if j == i else w.BG)

    def load(self, limits):
        """Called when the screen is opened: start editing from the Pico's values."""
        if limits is None:
            return
        self.values = dict(limits)
        self.saved = dict(limits)
        self._refresh("")

    def on_reply(self, msg):
        """Any limits line from the Pico while this screen is open."""
        if not self.pending:
            # plain GET:LIMITS: take it unless the operator has unsaved edits
            if self.values is None or self.values == self.saved:
                self.load(msg["limits"])
                return
            # unsaved edits: keep them, but still pick up limits this screen
            # didn't have yet (opened while the Pico ran older firmware)
            new = {k: v for k, v in msg["limits"].items() if k not in self.values}
            if new:
                self.values.update(new)
                self.saved.update(new)
                self._refresh("")
            return
        self.pending = False
        self.saved = dict(msg["limits"])
        if msg.get("ok"):
            self.values = dict(self.saved)
            self._refresh("Saved.")
        else:
            self._refresh("Rejected: %s" % msg.get("err"))

    def _adj(self, sign):
        """-/+ on the selected row, by that row's step."""
        key, _, _, step = ROWS[self.sel]
        if self.values is None or key not in self.values:
            return
        self.values[key] = max(0, self.values[key] + sign * step)
        self._refresh("")

    def _problem(self):
        for lo, hi in PAIRS:
            if lo not in self.values or (lo in OFF_WHEN_ZERO and self.values[lo] == 0):
                continue
            if self.values[lo] + MIN_GAP_G > self.values[hi]:
                return "%s too close to %s" % (lo.split("_")[1], hi.split("_")[1])
        for key, _, vessel, _ in ROWS:
            if vessel is not None and self.values.get(key, 0) > w.CAPACITY[vessel]:
                return "%s over capacity" % key
        t = self.values.get("refill_timeout_s")
        if t is not None and not REFILL_TIMEOUT_MIN_S <= t <= REFILL_TIMEOUT_MAX_S:
            return "Refill timeout must be %d-%d s" % (REFILL_TIMEOUT_MIN_S, REFILL_TIMEOUT_MAX_S)
        return None

    def _refresh(self, note):
        # change-only updates: +/- auto-repeats ~10x/s, and redrawing every
        # label each time fragmented the heap until the HMI reset (2026-10-03)
        for key, _, vessel, _ in ROWS:
            if key not in self.values:      # older Pico firmware without this limit
                w.set_text(self.val_lbls[key], "--")
                continue
            g = self.values[key]
            changed = self.saved is not None and g != self.saved.get(key)
            if key in OFF_WHEN_ZERO and g == 0:
                text = "off"
            elif vessel is None:
                text = "%d s" % g
            else:
                text = "%s %d%%" % (w.fmt_g(g), w.pct(vessel, g))
            w.set_text(self.val_lbls[key], text)
            w.set_text_color(self.val_lbls[key], w.AMBER if changed else w.TEXT)
        problem = self._problem()
        dirty = self.values != self.saved
        w.set_enabled(self.btn_save, dirty and problem is None)
        w.set_text(self.status, problem or note or ("Unsaved changes" if dirty else ""))
        w.set_text_color(self.status, w.RED if problem else w.MUTED)

    def _save(self):
        body = ",".join("%s=%d" % (r[0].upper(), self.values[r[0]])
                        for r in ROWS if r[0] in self.values)
        self.pending = True
        self.on_command("SET:" + body)
        w.set_text(self.status, "Saving...")

    def _defaults(self):
        self.pending = True
        self.on_command("RESET_LIMITS")
        w.set_text(self.status, "Restoring defaults...")

    def update(self, s):
        pass
