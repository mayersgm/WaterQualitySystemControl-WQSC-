"""Guided boiler cleaning screen (CLEAN mode; the sequence runs on the Pico,
see Pico/clean.py). Shows the 8 steps, what to do now, a live readout
(countdown, temperature, weight or TDS) and NEXT / CANCEL. Built on demand and
deleted on return, like the other secondary screens.
"""
import time
import lvgl as lv
import widgets as w

DESCALE_TEMP_F = 120    # mirror Pico/clean.py
STEAM_TEMP_F = 205
FLUSH_TDS_PPM = 30
DRAINED_G = 200
CONFIRM_MS = 4000       # CANCEL must be pressed twice within this

INTRO = ("Cleaning takes about 2 days. Step 1 lowers the boiler to the cleaning "
         "level by distilling without refilling, so start it at least 24 h before "
         "you want to descale. If a clean was interrupted, it resumes where it left off.")

TEXT = {
    "lower": "Step 1: lowering the boiler to the cleaning level by distilling "
             "(no refill). This can take up to a day.",
    "filter_out": "The boiler is at the cleaning level. Remove the charcoal filter, "
                  "then press NEXT to heat the water to %d F." % DESCALE_TEMP_F,
    "heat": "Step 2: heating the water to %d F for the descaler." % DESCALE_TEMP_F,
    "descaler": "The water is at %d F. Add the descaler, replace the cover, then "
                "press NEXT to start the 24 h soak." % DESCALE_TEMP_F,
    "soak": "Step 3: descaler soak. The heater stays off.",
    "drain": "Step 4: drain the boiler and vacuum out the scale residue. NEXT "
             "works once the boiler scale reads empty.",
    "fill": "Step 5: fill the boiler by hand with 50:50 water and white vinegar to "
            "the cleaning level, then press NEXT to start the 12 h soak.",
    "vinegar": "Step 5: vinegar soak. The heater stays off.",
    "drain2": "Step 6: drain the boiler and vacuum as needed. NEXT works once the "
              "boiler scale reads empty.",
    "refill": "Step 7: refilling the boiler with fresh water for sanitizing.",
    "steam": "Step 7: sanitizing with the charcoal filter out. The 30 min timer "
             "starts once the water is steaming (%d F)." % STEAM_TEMP_F,
    "filter_in": "Sanitizing done. Replace the charcoal filter and open the relief "
                 "valve so the flush water drains away, then press NEXT.",
    "flush": "Step 8: distilling to flush the system until TDS-1 stays under "
             "%d ppm for a minute. Nothing goes to the reservoir." % FLUSH_TDS_PPM,
    "done": "Flush complete. Close the relief valve, then press NEXT to resume "
            "normal distilling.",
}
NO_TEMP = "No boiler temperature reading: the heater is off. Check the thermistor."


def _hms(s):
    s = max(0, int(s))
    return "%d:%02d:%02d left" % (s // 3600, (s // 60) % 60, s % 60)


class CleaningScreen:
    def __init__(self, on_command, on_back):
        self.on_command = on_command
        self.scr = w.screen()
        self.level = None        # local edit of limits["clean_level"]
        self.saved_level = None
        self.pending = False
        self._cancel_armed = 0   # ticks_ms when CANCEL was pressed once
        self._cleaning = False

        head = w.box(self.scr, 0, 0, 320, 30, w.PANEL, radius=0)
        w.button(head, lv.SYMBOL.LEFT + " Back", on_back, 2, 2, 62, 26, w.GREY, w.FONT_S)
        w.label(head, "CLEANING", w.FONT_M).align(lv.ALIGN.LEFT_MID, 72, 0)
        self.step_lbl = w.label(head, "", color=w.MUTED)
        self.step_lbl.align(lv.ALIGN.RIGHT_MID, -8, 0)

        # 8 step boxes: done green, current amber, to come grey
        self.boxes = []
        for i in range(8):
            b = w.box(self.scr, 4 + i * 39, 34, 35, 16, w.PANEL, radius=3)
            w.label(b, str(i + 1)).center()
            self.boxes.append(b)

        self.text = w.label(self.scr, INTRO)
        self.text.set_width(308)
        self.text.set_pos(6, 56)
        self.readout = w.label(self.scr, "", w.FONT_L)
        self.readout.set_pos(6, 122)

        # cleaning level: adjustable before starting and during step 1
        self.lvl_row = w.box(self.scr, 0, 158, 320, 30, w.BG, radius=0)
        w.label(self.lvl_row, "Cleaning level", color=w.MUTED).set_pos(6, 8)
        self.lvl_val = w.label(self.lvl_row, "--", w.FONT_M)
        self.lvl_val.set_pos(104, 6)
        for sym, d, x in ((lv.SYMBOL.MINUS, -100, 186), (lv.SYMBOL.PLUS, 100, 228)):
            b = w.button(self.lvl_row, sym, lambda d=d: self._adj(d), x, 2, 38, 26,
                         w.PANEL, w.FONT_S, tone=w.TONE_ADJ)
            b.add_event_cb(lambda e, d=d: self._adj(d), lv.EVENT.LONG_PRESSED_REPEAT, None)
        self.btn_set = w.button(self.lvl_row, "Set", self._save_level, 270, 2, 46, 26,
                                w.GREEN, w.FONT_S, tone=w.TONE_CMD)
        w.set_enabled(self.btn_set, False)
        self.msg = w.label(self.scr, "", color=w.MUTED)
        self.msg.set_pos(6, 189)

        self.btn_cancel = w.button(self.scr, "CANCEL", self._cancel, 2, 201, 100, 37,
                                   w.GREY, tone=w.TONE_CMD)
        self.btn_next = w.button(self.scr, "START CLEAN", self._next, 188, 201, 130, 37,
                                 w.TEAL, tone=w.TONE_CMD)

    # -- limits (cleaning level) --
    def load(self, limits):
        if not limits or "clean_level" not in limits:
            return
        if self.level is None or self.level == self.saved_level:
            self.level = self.saved_level = limits["clean_level"]
        self._show_level()

    def on_reply(self, msg):
        if self.pending:
            self.pending = False
            self.saved_level = msg["limits"].get("clean_level", self.saved_level)
            if msg.get("ok"):
                self.level = self.saved_level
                w.set_text(self.msg, "Cleaning level saved.")
            else:
                w.set_text(self.msg, "Rejected: %s" % msg.get("err"))
        self.load(msg.get("limits"))

    def _adj(self, d):
        if self.level is not None:
            self.level = max(0, self.level + d)
            self._show_level()

    def _show_level(self):
        if self.level is None:
            return
        w.set_text(self.lvl_val, w.fmt_g(self.level))
        dirty = self.level != self.saved_level
        w.set_text_color(self.lvl_val, w.AMBER if dirty else w.TEXT)
        w.set_enabled(self.btn_set, dirty)

    def _save_level(self):
        self.pending = True
        self.on_command("SET:CLEAN_LEVEL:%d" % self.level)
        w.set_text(self.msg, "Saving...")

    # -- buttons --
    def _next(self):
        self.on_command("CLEAN:NEXT" if self._cleaning else "CLEAN")

    def _cancel(self):
        now = time.ticks_ms()
        if self._cancel_armed and time.ticks_diff(now, self._cancel_armed) < CONFIRM_MS:
            self._cancel_armed = 0
            self.on_command("CLEAN:CANCEL")
        else:
            self._cancel_armed = now
            w.set_button_text(self.btn_cancel, "Sure?")
            w.set_bg(self.btn_cancel, w.RED)

    # -- status in --
    def update(self, s):
        c = s.get("clean") if s.get("cmd") == "CLEAN" else None
        self._cleaning = c is not None
        if self._cancel_armed and time.ticks_diff(time.ticks_ms(), self._cancel_armed) >= CONFIRM_MS:
            self._cancel_armed = 0
        if not self._cancel_armed:
            w.set_button_text(self.btn_cancel, "CANCEL")
            w.set_bg(self.btn_cancel, w.GREY)

        if c is None:
            w.set_text(self.step_lbl, "")
            for b in self.boxes:
                w.set_bg(b, w.PANEL)
            w.set_text(self.text, INTRO)
            w.set_text(self.readout, "")
            w.set_hidden(self.lvl_row, False)
            w.set_hidden(self.btn_cancel, True)
            w.set_button_text(self.btn_next, "START CLEAN")
            w.set_enabled(self.btn_next, True)
            return

        phase, step = c.get("phase"), c.get("step", 0)
        w.set_text(self.step_lbl, "Step %d of 8" % step)
        for i, b in enumerate(self.boxes):
            w.set_bg(b, w.GREEN if i + 1 < step else (w.AMBER if i + 1 == step else w.PANEL))

        text = TEXT.get(phase, phase)
        if c.get("paused"):
            text = "Paused (restart or interrupted). Press NEXT to continue. " + text
        elif c.get("err") == "no_temp":
            text = NO_TEMP
        w.set_text(self.text, text)
        w.set_text(self.readout, self._readout(phase, c, s))

        w.set_hidden(self.lvl_row, phase != "lower")
        w.set_hidden(self.btn_cancel, False)
        w.set_button_text(self.btn_next, "NEXT")
        w.set_enabled(self.btn_next, bool(c.get("wait")) and bool(c.get("ready", True)))

    def _readout(self, phase, c, s):
        temp = s.get("temp_f")
        boiler = s.get("boiler_g")
        if c.get("left_s") is not None and (phase != "steam" or
                                           c["left_s"] < 30 * 60):
            return _hms(c["left_s"])
        if phase in ("heat", "steam"):
            target = DESCALE_TEMP_F if phase == "heat" else STEAM_TEMP_F
            return "%s / %d F" % ("--" if temp is None else "%d F" % temp, target)
        if phase in ("lower", "refill", "drain", "drain2", "fill"):
            return "Boiler %s" % w.fmt_g(None if boiler is None else round(boiler, -1))
        if phase == "flush":
            return "TDS-1 %d ppm" % (s.get("tds1_ppm") or 0)
        return ""
