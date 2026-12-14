import time
import _thread
import json
from machine import Pin, UART

from scale import Scale
from sensors import Thermistor, TDSSensor
from limits import Limits
from clean import Cleaning

# ---------------------------------------------------------------------------
# Pin map — see Phase0_Design.md
# ---------------------------------------------------------------------------
UART_ID = 0
UART_TX_PIN = 0
UART_RX_PIN = 1
UART_BAUD = 9600       # bench wiring can't reliably carry 115200 -- see Phase0_Design.md

# Pin map for the full mechanical system (real valves + pressure switch) on the
# WQCS PCB, as of 2026-11-25. Supersedes the old draft production map
# (GP10-14) in Phase0_Design.md sec 2.
class ActiveLowOutput:
    """Output for an opto-isolated MOSFET module (817C input stage: LED anode
    to VCC through 1k, cathode to IN), which switches on when IN is pulled LOW.
    Open-drain so "off" releases the pin rather than driving it high, which
    could still leak through the opto LED when VP5 is above 3.3V (VBUS is set to
    5.0V as of 2026-12-03, so VP5 is ~4.9V -- Phase0_Design.md sec 9). value()
    takes/returns the logical state (1 = on/energized), like a plain Pin.

    Releasing the pin turns the opto off, but the MOSFET only turns off if the board
    has a gate pull-down (10k gate->GND). Without one the gate floats and a
    valve can stay or come on with the Pico reset or removed -- see
    Phase0_Design.md sec 8 / docs/ODM.png,
    docs/wqcs_v2.pdf sheets 4-6. Firmware can't cover that case."""

    def __init__(self, pin_num):
        self._pin = Pin(pin_num, Pin.OPEN_DRAIN, value=1)
        self._on = 0

    def value(self, on=None):
        if on is None:
            return self._on
        self._on = 1 if on else 0
        self._pin.value(0 if self._on else 1)


MAIN_VALVE = ActiveLowOutput(19)      # 12V motorized, water main -> boiler, overflow shutoff;
                                      # the only valve held open for the whole run
REFILL_VALVE = ActiveLowOutput(18)    # 12V N/C solenoid, boiler refill (bench PCB: legacy GP18, DVM-confirmed 2026-09-26)
TRANSFER_VALVE = ActiveLowOutput(21)  # 12V N/C solenoid, collector -> reservoir. A booster
                                      # pump with its own 12V supply and pressure switch sits
                                      # upstream: opening this valve drops the line pressure and
                                      # starts the pump, closing it stops the pump. The Pico never
                                      # switches the pump directly.
BOILER_RELAY = Pin(11, Pin.OUT)       # reassigned 2026-11-25 (was GP16) for the full mechanical system
# Pressure switch in the segment between the main valve and the refill
# solenoid: when the solenoid is (actually) closed, blocked water builds
# static pressure there and the switch trips; when the solenoid is (actually)
# open, flow relieves that pressure. Only meaningful while the main valve is
# open -- see the stuck-valve cross-check in _control_step.
PRESSURE_SW = Pin(13, Pin.IN, Pin.PULL_UP)  # real switch, reassigned 2026-11-25 (was GP11 fed by the bench sim relay)
PRESSURE_SW_ACTIVE_HIGH = True   # N/C switch to GND: pressure pushes the contacts apart, pull-up reads HIGH
                                 # (per user 2026-11-26 -- confirm in the in-circuit test). A broken wire
                                 # also reads HIGH ("pressure"), which trips the stuck-closed check
                                 # while refilling -- fails toward a fault, not silence.

# GP16 (I2C0 SDA) / GP17 (I2C0 SCL) RESERVED for an SHT31 temp/humidity sensor
# (not in hand yet) -- temperature source for TDS compensation. Do not assign.
LED = Pin(25, Pin.OUT)             # core-0 heartbeat



def all_outputs_off():
    """Fail-safe: heater off, every valve closed. Safe to call from either core."""
    for pin in (MAIN_VALVE, REFILL_VALVE, TRANSFER_VALVE, BOILER_RELAY):
        pin.value(0)


all_outputs_off()

# ---------------------------------------------------------------------------
# Weight thresholds, grams post-tare — see Phase0_Design.md sec 3
# ---------------------------------------------------------------------------
BOILER_CAPACITY_G = 3785       # 1 gal
COLLECTOR_CAPACITY_G = 11356   # 3 gal (was 2 gal; changed 2026-12-02)
RESERVOIR_CAPACITY_G = 11356   # 3 gal (was 9 gal; changed 2026-12-02)

# Fixed safety limits -- NOT operator-adjustable.
# BENCH TEST VALUES -- revert every value marked "prod:" to the production
# number before Phase 6. Overflow ceilings: 900/900/1200 g while only ~1-2 kg
# of reference weight was available; 3700 g each (2026-12-02) for 1 gal bench
# tanks; collector/reservoir at their production values since 2026-12-08, when
# the bench moved to the real 3 gal jars.
BOILER_OVERFLOW_G = 3700       # prod: 3700 -- hard safety cutoff, above any FULL setpoint
COLLECTOR_OVERFLOW_G = 10800   # prod: 10800 -- catches a transfer that never happens (valve/pump)
RESERVOIR_OVERFLOW_G = 11000   # prod: 11000 -- catches a transfer valve stuck open
DRY_TANK_FLOOR_G = 200         # heater never runs below this boiler weight

# Transfer-valve leak check (weight-based). With the transfer closed the
# collector can only gain weight and the
# reservoir can only gain by leaking, so a drop from the collector's peak AND
# a rise from the reservoir's low point since closing means it's passing water.
LEAK_DROP_G = 300
LEAK_RISE_G = 150

# Transfer stall check: the transfer is pumped (booster pump behind the
# solenoid), so while the valve is open the collector must keep dropping.
# If it hasn't fallen TRANSFER_STALL_DROP_G since the last progress mark
# within TRANSFER_STALL_S, the pump/valve/line has failed (dead pump, blown
# fuse, valve not opening, blocked tube, empty pickup) -- close the valve,
# which also stops the pump running dry. PROVISIONAL: the rated "100 GPD"
# (~4.4 g/s) is a membrane rating; set these from a measured transfer.
TRANSFER_STALL_DROP_G = 100
TRANSFER_STALL_S = 180

# Default fill/drain setpoints, used until the operator changes them from the
# HMI (SET:...), which persists them to limits.json -- see limits.py.
DEFAULT_LIMITS = {
    "boiler_topoff": 3200,      # prod: 3200 -- refill turns on below this (covers cold-start empty too)
    "boiler_full": 3600,        # prod: 3600 -- refill turns off at/above this
    "collector_empty": 300,    # prod: 300
    "collector_full": 10500,     # prod: 10500
    "collector_resume": 7875,   # prod: 7875 (75% of FULL) -- after FULL pauses distilling,
                               #   it resumes only once the collector is below this, so
                               #   scale noise around FULL can't cycle the heater (2026-12-13)
    "reservoir_full": 10800,    # prod: 10800 -- usable reservoir capacity for the transfer rule
                               #   (must be >= COLLECTOR_OVERFLOW_G, see limits.py)
    "reservoir_low": 3000,      # prod: 3000 -- below this a transfer may start before the
                               #   collector is FULL (0 = off)
    "refill_timeout_s": 300,    # prod: 300 -- seconds; operator-adjustable since 2026-12-03
                               #   because refill time depends on the supply pressure
    "clean_level": 1900,       # CLEAN mode descaling level: about half of the 1 gal boiler,
                               #   just above the scale line (set on the cleaning screen)
}
# Smallest batch worth running the booster pump for. A transfer only starts if
# the reservoir has at least this much room below FULL, and an early (reservoir
# LOW) transfer only if the collector holds at least this much above EMPTY, so
# the pump never cycles on a few grams.
TRANSFER_MIN_BATCH_G = 200

FAULT_KEYS = ("tds1", "overflow", "refill_timeout", "valve_stuck",
              "collector_overflow", "reservoir_overflow", "transfer_leak",
              "transfer_stall",  # transfer open but the collector isn't dropping
              "clean_heat",      # CLEAN: heater ran HEAT_TIMEOUT_S without reaching temp
              "controller",   # control loop raised or stalled (see loop_once/supervise)
              "sensor")       # SENSOR_FAIL_PASSES consecutive failed sensor reads

TDS_FAULT_PPM = 50             # carried over from old system's contamination threshold

DEBOUNCE_CONFIRMS = 3           # consecutive control-loop passes to confirm a threshold crossing
LOOP_PERIOD_S = 1.0
# Stuck-solenoid check (pressure switch). After the main valve or refill
# solenoid changes state, the line needs time to settle: the motorized main
# valve has to travel, and pressure has to build (1.75-1.9 s measured
# 2026-12-01 on the bench with the 100 GPD booster pump as the source) or
# bleed off (<0.1 s). The check is skipped for VALVE_SETTLE_S after any valve
# change, then needs STUCK_CONFIRMS consecutive bad passes, so pump pulsation
# or a brief pressure dip (a 1.2 s dropout was seen on the bench) can't latch
# it. Before this, a 3-pass debounce starting on the same pass that opened the
# main valve raced the pressure build and latched valve_stuck on START.
# Re-measure on mains pressure.
VALVE_SETTLE_S = 10
STUCK_CONFIRMS = 5
# Core 1 forces every output off and stops sending status if core 0's control
# loop hasn't completed a pass for this long (a blocked sensor read, or core 0
# dead after an uncaught exception). Before 2026-10-01, core 1 kept re-sending
# the last status with the heater on while nothing was enforcing the interlocks.
STALL_MS = 5000
SENSOR_FAIL_PASSES = 5         # consecutive failed reads before the "sensor" fault latches

# Operator commands. RUN/STANDBY are not commands -- they're reported below
# as derived *state* (what the system is actually doing), since sending RUN
# never did anything distinct in the old protocol (see Phase0_Design.md).
CMD_START, CMD_STOP, CMD_STERILIZE, CMD_RESET = "START", "STOP", "STERILIZE", "RESET"
KNOWN_CMDS = (CMD_START, CMD_STOP, CMD_STERILIZE, CMD_RESET)
# Guided cleaning (Pico/clean.py): CLEAN starts/resumes it, CLEAN:NEXT confirms
# an operator step, CLEAN:CANCEL abandons it. Replaced EMPTY (2026-12-06),
# which only parked everything once the boiler drain valve became manual.
CMD_CLEAN = "CLEAN"

# Reported state values (status "state" field, not operator-settable)
STATE_FAULT = "FAULT"
STATE_STOPPED = "STOPPED"
STATE_CLEAN = "CLEAN"
STATE_STANDBY = "STANDBY"      # collector reached FULL -- paused until below RESUME
STATE_RUN = "RUN"              # actively distilling or sterilizing
STATE_IDLE = "IDLE"            # commanded START but not yet heating (e.g. boiler still filling)


class Debounce:
    """Requires N consecutive true readings before confirming a condition.
    Prevents a single noisy/mid-transition sensor sample from tripping a
    valve or fault decision (see Phase 1 calibration notes)."""

    def __init__(self, confirms=DEBOUNCE_CONFIRMS):
        self.confirms = confirms
        self.count = 0

    def check(self, condition):
        self.count = self.count + 1 if condition else 0
        return self.count >= self.confirms


class Wqcs:
    def __init__(self):
        self.scales = {
            "boiler": Scale("boiler", 2, 3),
            "collector": Scale("collector", 4, 5),
            "reservoir": Scale("reservoir", 6, 7),
        }
        self.thermistor = Thermistor(adc_pin=26)
        self.tds1 = TDSSensor("tds1", adc_pin=27)   # distiller -> collector
        self.tds2 = TDSSensor("tds2", adc_pin=28)   # distribution pump outlet

        self.limits = Limits(
            DEFAULT_LIMITS,
            {"boiler": BOILER_OVERFLOW_G, "collector": COLLECTOR_OVERFLOW_G,
             "reservoir": RESERVOIR_OVERFLOW_G},
            DRY_TANK_FLOOR_G,
        )

        self.cmd = CMD_STOP     # safe default until the operator sends START
        self.cleaning = Cleaning()
        if self.cleaning.active:
            # rebooted mid-clean: carry on (soak timers run on, anything that
            # drives outputs waits for NEXT -- see clean.py)
            self.cmd = CMD_CLEAN
        self._last_pass_ms = None
        self._pending = []
        self._pending_lock = _thread.allocate_lock()
        # One-off reply lines (e.g. limits) queued by core 0 for core 1 to send
        self._outbox = []
        self._outbox_lock = _thread.allocate_lock()

        self.heater_on = False
        self.refill_open = False
        self.refill_started_at = None
        self.transfer_active = False
        # set when the collector reaches FULL, cleared once it is below RESUME.
        # None until the first sensor pass: a restart (flash, power cut) loses
        # the latch, so the first reading decides it -- see _control_step.
        self.collector_paused = None
        # leak-check references, re-armed whenever the transfer valve closes
        self._leak_ref_collector = None
        self._leak_ref_reservoir = None
        # stall-check progress mark, armed while the transfer valve is open
        self._stall_ref_g = None
        self._stall_ref_ms = 0

        # Recoverable faults (need ACK/RESET to clear). Any latched fault stops
        # distillation: main valve closed, refill and heater off.
        self.faults = {k: False for k in FAULT_KEYS}
        # Informational only, non-latching
        self.alert_tds2 = False

        self._db_boiler_full = Debounce()
        self._db_boiler_topoff = Debounce()
        self._db_boiler_overflow = Debounce()
        self._db_collector_full = Debounce()
        self._db_collector_empty = Debounce()
        self._db_collector_resume = Debounce()
        self._db_reservoir_full = Debounce()
        self._db_reservoir_low = Debounce()
        self._db_collector_overflow = Debounce()
        self._db_reservoir_overflow = Debounce()
        self._db_transfer_room = Debounce()   # reservoir has room for a batch
        self._db_transfer_leak = Debounce()
        self._db_tds1_fault = Debounce()
        self._db_tds2_alert = Debounce()
        self._db_valve_stuck_open = Debounce(STUCK_CONFIRMS)    # commanded closed, pressure still says flowing
        self._db_valve_stuck_closed = Debounce(STUCK_CONFIRMS)  # commanded open, pressure still says blocked
        self._db_clean_fill_full = Debounce()     # CLEAN: boiler reached the fill target
        self._valve_state = None                  # (main_close, refill_open) last pass
        self._valves_changed_ms = time.ticks_ms() # when either last changed

        self.last_status = {}
        self._beat = time.ticks_ms()   # core 0 heartbeat, written once per pass
        self._stalled = False          # set by core 1 when the heartbeat goes stale
        self._sensor_fails = 0

    # -- command queue: core 1 (UART) is the producer, core 0 the consumer --
    def queue_command(self, line):
        with self._pending_lock:
            self._pending.append(line)

    def _drain_commands(self):
        with self._pending_lock:
            cmds, self._pending = self._pending, []
        for line in cmds:
            self._handle_command(line)

    def _handle_command(self, line):
        line = line.strip().upper()
        if not line:
            return
        parts = line.split(":")
        verb = parts[0]

        if verb in KNOWN_CMDS:
            if self.cmd == CMD_CLEAN:
                self.cleaning.leave()   # progress kept; CLEAN resumes it
            self.cmd = verb
            if verb == CMD_RESET:
                self._clear_faults()

        elif verb == CMD_CLEAN and len(parts) == 1:
            self.cleaning.start()
            self.cmd = CMD_CLEAN

        elif verb == CMD_CLEAN and len(parts) == 2 and parts[1] == "NEXT":
            if self.cmd == CMD_CLEAN and self.cleaning.next() == "done":
                self.cmd = CMD_START    # cleaned and flushed: normal operation

        elif verb == CMD_CLEAN and len(parts) == 2 and parts[1] == "SKIP":
            self.cleaning.skip_timer()  # bench testing only; no button sends it

        elif verb == CMD_CLEAN and len(parts) == 2 and parts[1] == "CANCEL":
            self.cleaning.cancel()
            if self.cmd == CMD_CLEAN:
                self.cmd = CMD_STOP

        elif verb == "TARE" and len(parts) == 2:
            name = parts[1].lower()
            if name in self.scales:
                self.scales[name].tare()
                self._leak_ref_collector = None  # weights jumped; re-arm leak check
                self._leak_ref_reservoir = None

        elif verb == "CAL" and len(parts) == 3:
            name = parts[1].lower()
            if name in self.scales:
                try:
                    self.scales[name].calibrate(float(parts[2]))
                except (ValueError, RuntimeError) as e:
                    print(f"CAL error: {e}")

        elif verb == "ACK":
            self._clear_faults()

        # SET:<KEY>:<g>  or atomically  SET:<KEY>=<g>,<KEY>=<g>,...
        elif verb == "SET" and len(parts) in (2, 3):
            try:
                if len(parts) == 3:
                    changes = {parts[1].lower(): float(parts[2])}
                else:
                    changes = {}
                    for item in parts[1].split(","):
                        k, v = item.split("=")
                        changes[k.strip().lower()] = float(v)
                err = self.limits.update(changes)
            except ValueError:
                err = "malformed SET"
            self._reply_limits(err)

        # TDSCAL:TDS1 / TDSCAL:TDS2 -- zero the probe (must be in clean water)
        elif verb == "TDSCAL" and len(parts) == 2:
            sensor = {"TDS1": self.tds1, "TDS2": self.tds2}.get(parts[1])
            if sensor is None:
                self._reply({"tdscal": {"sensor": parts[1].lower(), "ok": False,
                                        "err": "unknown sensor"}})
            else:
                try:
                    v = sensor.calibrate_zero()
                    self._reply({"tdscal": {"sensor": sensor.name, "ok": True,
                                            "offset_v": round(v, 4)}})
                except ValueError as e:
                    self._reply({"tdscal": {"sensor": sensor.name, "ok": False,
                                            "err": str(e)}})

        elif verb == "GET" and len(parts) == 2 and parts[1] == "LIMITS":
            self._reply_limits(None)

        elif verb == "RESET_LIMITS":
            self.limits.reset()
            self._reply_limits(None)

    def _check_transfer_leak(self, collector_g, reservoir_g):
        """True (debounced) if the closed transfer valve is passing water.

        While closed, track the collector's peak and the reservoir's low point;
        distillate only raises the collector and the pump only lowers the
        reservoir, so a collector drop plus a reservoir rise from those marks
        means water is moving between them. Pump draw can only hide a leak
        (the overflow faults are the backstop), never fake one."""
        if self.transfer_active:
            self._db_transfer_leak.check(False)
            return False
        if self._leak_ref_collector is None:
            self._leak_ref_collector = collector_g
            self._leak_ref_reservoir = reservoir_g
        self._leak_ref_collector = max(self._leak_ref_collector, collector_g)
        self._leak_ref_reservoir = min(self._leak_ref_reservoir, reservoir_g)
        leaking = (self._leak_ref_collector - collector_g >= LEAK_DROP_G and
                   reservoir_g - self._leak_ref_reservoir >= LEAK_RISE_G)
        return self._db_transfer_leak.check(leaking)

    def _check_transfer_stall(self, collector_g):
        """True if the transfer has been open TRANSFER_STALL_S without the
        collector dropping TRANSFER_STALL_DROP_G from the last progress mark.
        Judged on the valve state applied last pass (what is really open)."""
        if not self.transfer_active:
            self._stall_ref_g = None
            return False
        now = time.ticks_ms()
        if (self._stall_ref_g is None
                or collector_g <= self._stall_ref_g - TRANSFER_STALL_DROP_G):
            self._stall_ref_g = collector_g
            self._stall_ref_ms = now
            return False
        return time.ticks_diff(now, self._stall_ref_ms) > TRANSFER_STALL_S * 1000

    def _clear_faults(self):
        for k in self.faults:
            self.faults[k] = False
        # after a leak ACK, judge any further leaking from the current weights
        self._leak_ref_collector = None
        self._leak_ref_reservoir = None

    def _reply_limits(self, err):
        self._reply({"limits": self.limits.values, "ok": err is None, "err": err})

    def _reply(self, msg):
        """Queue a one-off reply line for core 1 to send to the ESP32."""
        print(msg)
        with self._outbox_lock:
            self._outbox.append(json.dumps(msg).encode() + b"\n")

    # -- main control loop (core 0) ------------------------------------------
    def run(self):
        _thread.start_new_thread(self._uart_thread, ())
        while True:
            self.loop_once()
            time.sleep(LOOP_PERIOD_S)

    def loop_once(self):
        """One control pass. Never raises: an error leaves every output off
        and latches the 'controller' fault (ACK to clear) instead of killing
        core 0 while core 1 keeps reporting stale status."""
        if self._stalled:
            # core 1 already forced the outputs off while this loop was stuck
            self._stalled = False
            self.faults["controller"] = True
            print("control loop was stalled; outputs had been forced off")
        try:
            self._drain_commands()
            self._control_step()
        except Exception as e:
            print("control loop error:", repr(e))
            self.faults["controller"] = True
            self._fail_safe(e)
        self._beat = time.ticks_ms()

    def _fail_safe(self, err):
        """Everything off, and publish it: core 1 keeps sending last_status,
        so leaving it untouched would show the heater on and stale weights."""
        all_outputs_off()
        self.heater_on = self.refill_open = self.transfer_active = False
        self.refill_started_at = None
        self.last_status = dict(self.last_status, state=STATE_FAULT, heater=0,
                                valves={"main": 0, "refill": 0, "transfer": 0},
                                fault=dict(self.faults), error=repr(err)[:80])

    def supervise(self, now):
        """Core 1, every pass: True while core 0's control loop is alive. If it
        has stalled, keep every output off; the caller stops sending status so
        the ESP32 shows NO LINK (and pushes a phone alert) rather than frozen
        values."""
        if time.ticks_diff(now, self._beat) <= STALL_MS:
            return True
        all_outputs_off()
        if not self._stalled:
            self._stalled = True
            print("control loop stalled > %d ms; outputs forced off" % STALL_MS)
        return False

    def _control_step(self):
        now_ms = time.ticks_ms()
        # seconds since the last pass, for the cleaning timers; capped so a
        # stalled loop can't fast-forward a soak
        dt_s = 0.0 if self._last_pass_ms is None else min(
            10.0, time.ticks_diff(now_ms, self._last_pass_ms) / 1000)
        self._last_pass_ms = now_ms
        try:
            boiler_g = self.scales["boiler"].read_grams()
            collector_g = self.scales["collector"].read_grams()
            reservoir_g = self.scales["reservoir"].read_grams()
            temp_f = self.thermistor.read_fahrenheit()
            tds1_ppm = self.tds1.read_ppm()
            tds2_ppm = self.tds2.read_ppm()
            pressure_detected = bool(PRESSURE_SW.value()) == PRESSURE_SW_ACTIVE_HIGH
        except Exception as e:
            # A flaky/disconnected sensor must not leave actuators in a
            # stale or unknown state — force everything off and retry
            # next loop rather than crashing core 0.
            print(f"Sensor read error: {e}")
            self._sensor_fails += 1
            if self._sensor_fails >= SENSOR_FAIL_PASSES:
                self.faults["sensor"] = True
            self._fail_safe(e)
            return
        self._sensor_fails = 0

        # Only START drives the fill/refill/transfer maintenance loop.
        # STERILIZE uses whatever water is already in the boiler; STOP/RESET
        # park everything; CLEAN follows the cleaning plan (Pico/clean.py).
        active = self.cmd == CMD_START
        cleaning = self.cmd == CMD_CLEAN

        # ---- debounced condition checks ------------------------------------
        boiler_overflow = self._db_boiler_overflow.check(boiler_g >= BOILER_OVERFLOW_G)
        lim = self.limits
        boiler_full = self._db_boiler_full.check(boiler_g >= lim["boiler_full"])
        boiler_topoff = self._db_boiler_topoff.check(boiler_g < lim["boiler_topoff"])
        collector_full = self._db_collector_full.check(collector_g >= lim["collector_full"])
        collector_empty = self._db_collector_empty.check(collector_g <= lim["collector_empty"])
        collector_resume = self._db_collector_resume.check(collector_g < lim["collector_resume"])
        reservoir_full = self._db_reservoir_full.check(reservoir_g >= lim["reservoir_full"])
        reservoir_low = self._db_reservoir_low.check(reservoir_g < lim["reservoir_low"])
        # Capacity rule: a transfer only starts if the reservoir can take the
        # collector's entire contents, decided by weight up front.
        room = reservoir_g + TRANSFER_MIN_BATCH_G <= lim["reservoir_full"]
        transfer_room = self._db_transfer_room.check(room)
        tds1_bad = self._db_tds1_fault.check(tds1_ppm >= TDS_FAULT_PPM)
        tds2_bad = self._db_tds2_alert.check(tds2_ppm >= TDS_FAULT_PPM)

        # ---- safety interlocks, checked every loop, independent of state --
        if boiler_overflow:
            self.faults["overflow"] = True
        if self._db_collector_overflow.check(collector_g >= COLLECTOR_OVERFLOW_G):
            self.faults["collector_overflow"] = True   # e.g. transfer stuck closed
        if self._db_reservoir_overflow.check(reservoir_g >= RESERVOIR_OVERFLOW_G):
            self.faults["reservoir_overflow"] = True   # e.g. transfer stuck open
        # CLEAN flush step: high TDS-1 is expected and the transfer is blocked
        if tds1_bad and not (cleaning and self.cleaning.suppresses_tds1()):
            self.faults["tds1"] = True
        if self._check_transfer_leak(collector_g, reservoir_g):
            self.faults["transfer_leak"] = True
        if self._check_transfer_stall(collector_g):
            self.faults["transfer_stall"] = True
        self.alert_tds2 = tds2_bad  # non-latching, informational only
        any_fault = any(self.faults.values())

        if cleaning:
            plan = self.cleaning.step(dt_s, boiler_g, temp_f, tds1_ppm, lim, any_fault)
            if plan["fault"]:
                self.faults[plan["fault"]] = True
                any_fault = True

        # STANDBY: the collector reached FULL, whatever the reservoir holds
        # (little headroom above FULL, and a 3 gal transfer takes minutes).
        # Production pauses; if the reservoir has room the transfer drains the
        # collector meanwhile, and production resumes once the collector drops
        # below RESUME. If the reservoir is full, STANDBY holds until it is
        # drawn down. Until 2026-12-13 production resumed just below FULL, and
        # scale noise around FULL cycled the heater on and off.
        if self.collector_paused is None:
            # First pass after a restart: whether production had paused at FULL
            # is unknown, so anything at or above RESUME starts out paused (and
            # transfers down). Until 2026-12-13 it started unpaused, so a reboot
            # with the collector between RESUME and FULL distilled on to FULL.
            self.collector_paused = collector_g >= lim["collector_resume"]
        if collector_full:
            self.collector_paused = True
        elif collector_resume:
            self.collector_paused = False
        downstream_full = self.collector_paused

        if cleaning:
            main_close = (any_fault or not plan["main"]
                          or (plan["pause_when_full"] and downstream_full))
        else:
            main_close = any_fault or downstream_full or not active

        # ---- boiler fill: main valve stays open through the whole sequence,
        # the refill solenoid does the actual metering -----------------------
        MAIN_VALVE.value(0 if main_close else 1)

        # CLEAN steps fill to a set weight; otherwise the normal topoff/full band
        target = plan["refill_to"] if cleaning else None
        if target is not None and target != "normal":
            fill_full = self._db_clean_fill_full.check(boiler_g >= target)
            fill_low = not fill_full
        else:
            self._db_clean_fill_full.check(False)
            fill_full, fill_low = boiler_full, boiler_topoff
        want_refill = (not main_close) and (not fill_full) and fill_low
        if want_refill and not self.refill_open:
            self.refill_open = True
            self.refill_started_at = time.ticks_ms()
        if self.refill_open and (fill_full or main_close):
            self.refill_open = False
            self.refill_started_at = None
        if self.refill_open and self.refill_started_at is not None:
            if time.ticks_diff(time.ticks_ms(), self.refill_started_at) > lim["refill_timeout_s"] * 1000:
                self.faults["refill_timeout"] = True
                self.refill_open = False
                self.refill_started_at = None
        REFILL_VALVE.value(1 if self.refill_open else 0)

        # ---- stuck-solenoid cross-check via the pressure switch --------------
        # Only meaningful with the main valve actually open (source pressure
        # present); with it closed there's nothing to read either way. Skipped
        # while the line settles after any valve change (see VALVE_SETTLE_S).
        valve_state = (main_close, self.refill_open)
        if valve_state != self._valve_state:
            self._valve_state = valve_state
            self._valves_changed_ms = time.ticks_ms()
        settled = time.ticks_diff(time.ticks_ms(), self._valves_changed_ms) >= VALVE_SETTLE_S * 1000
        if not main_close and settled:
            stuck_open = self._db_valve_stuck_open.check(not self.refill_open and not pressure_detected)
            stuck_closed = self._db_valve_stuck_closed.check(self.refill_open and pressure_detected)
            if stuck_open or stuck_closed:
                self.faults["valve_stuck"] = True
        else:
            self._db_valve_stuck_open.check(False)
            self._db_valve_stuck_closed.check(False)

        # ---- heater, dry-tank protected (never heat below the empty floor) --
        # STANDBY (downstream full) only pauses production (START); it
        # doesn't apply to STERILIZE, which doesn't produce collectible output.
        if cleaning:
            want_heat = plan["heater"] and not (plan["pause_when_full"] and downstream_full)
        else:
            want_heat = ((self.cmd == CMD_START and not downstream_full)
                         or self.cmd == CMD_STERILIZE)
        self.heater_on = want_heat and not any_fault and boiler_g >= DRY_TANK_FLOOR_G
        BOILER_RELAY.value(1 if self.heater_on else 0)

        # ---- collector -> reservoir transfer, gated on system being active --
        # Blocked while the collector may hold bad water (TDS-1) or the
        # transfer path itself is suspect (leak / stall / reservoir overflow). A
        # collector overflow does NOT block it: transferring relieves it.
        blocked = (self.faults["tds1"] or self.faults["transfer_leak"]
                   or self.faults["transfer_stall"] or self.faults["reservoir_overflow"])
        # Starts when the collector is FULL (and again whenever there's room
        # while production stays paused, i.e. until the collector is below
        # RESUME), or early when the reservoir is below LOW and the collector
        # holds a useful batch, and only if the
        # reservoir has room for at least a batch. It moves whatever fits:
        # it stops at collector EMPTY or reservoir FULL, whichever comes
        # first, and the next batch starts once the reservoir is drawn down.
        # (Until 2026-12-02 it waited until the WHOLE collector fit, which
        # with equal 3 gal tanks meant waiting for a near-empty reservoir.)
        early = (reservoir_low
                 and collector_g >= lim["collector_empty"] + TRANSFER_MIN_BATCH_G)
        # CLEAN: only step 1 (still normal water) may transfer
        may_transfer = active or (cleaning and plan["transfer"])
        if (not self.transfer_active and may_transfer and not blocked
                and (self.collector_paused or early) and transfer_room):
            self.transfer_active = True
            self._leak_ref_collector = self._leak_ref_reservoir = None
        if self.transfer_active and (not may_transfer or blocked or collector_empty
                                     or reservoir_full):
            self.transfer_active = False
        TRANSFER_VALVE.value(1 if self.transfer_active else 0)

        # ---- derived state, reported for the HMI/monitor --------------------
        if any_fault:
            state = STATE_FAULT
        elif self.cmd in (CMD_STOP, CMD_RESET):
            # RESET parks everything like STOP (it reported IDLE before 2026-12-06)
            state = STATE_STOPPED
        elif cleaning:
            state = STATE_CLEAN
        elif self.cmd == CMD_START and downstream_full:
            state = STATE_STANDBY
        elif self.heater_on:
            state = STATE_RUN
        else:
            state = STATE_IDLE

        self.last_status = {
            "cmd": self.cmd,
            "state": state,
            "temp_f": temp_f,
            "tds1_ppm": round(tds1_ppm, 1),
            "tds2_ppm": round(tds2_ppm, 1),
            "boiler_g": round(boiler_g, 1),
            "collector_g": round(collector_g, 1),
            "reservoir_g": round(reservoir_g, 1),
            "valves": {
                "main": MAIN_VALVE.value(),
                "refill": REFILL_VALVE.value(),
                "transfer": TRANSFER_VALVE.value(),
            },
            "pressure_sw": pressure_detected,
            "heater": int(self.heater_on),
            "fault": dict(self.faults),
            "alert": {"tds2": self.alert_tds2},
        }
        if cleaning:
            self.last_status["clean"] = self.cleaning.status()
        # Local print on the Pico's own USB console -- independent of the
        # ESP32 UART link, so bench verification works even while that
        # link's telemetry direction is unreliable (see Phase0_Design.md).
        print(self.last_status)
        LED.value(not LED.value())

    # -- UART link to ESP32-S3 (core 1) --------------------------------------
    def _uart_thread(self):
        # txbuf must exceed one status line: rp2's uart.write() queues only
        # what fits in the TX ring buffer (default 256B + 32B FIFO) and
        # silently drops the rest, which truncated every ~400B status line.
        uart = UART(UART_ID, baudrate=UART_BAUD, tx=Pin(UART_TX_PIN), rx=Pin(UART_RX_PIN),
                    txbuf=1024, rxbuf=256)
        buf = b""
        last_status_send = time.ticks_ms()
        while True:
            if uart.any():
                buf += uart.read()
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        self.queue_command(line.decode().strip())
                    except UnicodeError:
                        pass

            with self._outbox_lock:
                replies, self._outbox = self._outbox, []
            for line in replies:
                self._write_all(uart, line)

            now = time.ticks_ms()
            alive = self.supervise(now)
            if time.ticks_diff(now, last_status_send) >= 1000:
                if self.last_status and alive:
                    self._write_all(uart, json.dumps(self.last_status).encode() + b"\n")
                last_status_send = now

            time.sleep_ms(50)

    @staticmethod
    def _write_all(uart, data):
        mv = memoryview(data)
        while mv:
            n = uart.write(mv) or 0
            mv = mv[n:]
            if not n:
                time.sleep_ms(5)


if __name__ == "__main__":
    Wqcs().run()
