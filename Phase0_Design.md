# WQCS Hardware Upgrade — Phase 0 Design

Draft BOM, pin map, weight thresholds, and UART protocol for the new scale-based
control system. This supersedes the float-switch/I2C design described in
`System_Analysis.md`. Values marked (draft) should be confirmed/adjusted during
Phase 1 calibration and Phase 6 bench testing against the real containers.

## 1. Bill of materials

| Component | Qty | Notes |
|---|---|---|
| Raspberry Pi Pico 2 (RP2350A, plain — not W) | 1 | Main controller. Dual-core Arm Cortex-M33 (MicroPython runs Arm mode), 4MB flash, USB-C. No wireless needed — ESP32 owns all wireless duties. Pin/API-compatible with original Pico for everything this firmware uses. |
| ESP32 display module (DIYmalls/Sunton ESP32-2432S032C, plain ESP32-WROOM-32, not S3) | 1 | HMI, replaces PyPortal. UART to Pico via GPIO22 (TX) / GPIO35 (RX, input-only) on the board's P3 header. Owns BLE/WiFi for future iPhone app (Phase 8) — original ESP32 has WiFi + Bluetooth Classic + BLE. |
| Load cell, 50kg | 12 | 4 per scale × 3 scales |
| HX711 ADC | 3 | 1 per scale (4 cells → 1 summing junction box → 1 HX711) |
| Junction box (4-cell summing) | 3 | One per scale platform |
| 1 gal distiller boiler + cooling system | 1 | Existing design intent (condenser fan) |
| 3 gal water collection jar | 1 | Changed 2026-12-02 (was 2 gal) |
| 3 gal storage reservoir | 1 | Changed 2026-12-02 (was 9 gal) |
| Motorized valve (12V) — water main → boiler | 1 | Doubles as overflow safety shutoff. The only valve held open for the whole run |
| Booster pump (12V, "100 GPD" 6800-type) — collector → reservoir | 1 | **Changed 2026-11-07** (replaces the motorized transfer valve). Own 12V supply and own pressure (demand) switch; **no Pico control line** |
| 12V N/C solenoid valve — transfer (DIGITEN 1/4" RO inlet valve) | 1 | Downstream of the booster pump, on the old transfer-valve output. Opening it drops line pressure and the pump starts; closing it stops the pump. Open only during a transfer (2-3 gal) |
| 12V magnetic (solenoid) valve — boiler refill | 1 | Not motorized; DC solenoid, switched via an opto-isolated MOSFET module, same as the other valve outputs. **Each valve channel needs a 10 kΩ gate pull-down added — see §8** |
| Boiler drain valve | 1 | **Manual valve, no Pico control** — hand-operated, used only when cleaning the distiller |
| Boiler power relay/receptacle | 1 | |
| TDS sensor — TDS-1 | 1 | Inline, distiller output → collector |
| TDS sensor — TDS-2 | 1 | On distribution pump outlet (monitoring only) |
| NTC thermistor | 1 | Boiler temperature (carried over from old system) |
| Distribution pump (self-contained, pressure-activated) | 1 | Own pressure switch/power — **no Pico control line** |
| Pressure switch — main valve ↔ refill solenoid segment | 1 | Detects stuck-open/stuck-closed refill solenoid by reading back-pressure in the segment between the two valves (see §4) |

## 2. Pico pin map

> **Current wiring (2026-11-25, full mechanical system on the WQCS PCB)** —
> this is what `Pico/main.py` uses; the draft GP10-14 assignments in the table
> below and the bench table in §6 are superseded:
>
> | Function | GPIO |
> |---|---|
> | Main supply valve | GP19 |
> | Boiler refill solenoid | GP18 |
> | Transfer solenoid | GP21 |
> | Boiler power relay | **GP11** |
> | Pressure switch (real, pull-up) | **GP13** |
> | SHT31 temp/humidity (I2C0 SDA / SCL) — reserved, sensor not in hand; temperature for TDS compensation | **GP16 / GP17** |
> | Bench pressure-sim relay (GP10) | removed |
>
> UART (GP0/1), scales (GP2-7), thermistor/TDS (GP26-28) and LED (GP25) unchanged.
> Containers remain 1 gal for the final simulation before installation.

Original draft:

Only 3 true ADC-capable pins exist on the Pico (GP26-28) — they map exactly to
the 3 analog signals needed (thermistor, TDS-1, TDS-2).

| Function | GPIO | Type |
|---|---|---|
| Boiler NTC thermistor | GP26 (ADC0) | Analog in |
| TDS-1 (distiller → collector) | GP27 (ADC1) | Analog in |
| TDS-2 (distribution pump outlet) | GP28 (ADC2) | Analog in |
| UART0 TX → ESP32 GPIO35 (RX) | GP0 | UART |
| UART0 RX ← ESP32 GPIO22 (TX) | GP1 | UART |
| Boiler scale HX711 DOUT | GP2 | Digital in |
| Boiler scale HX711 SCK | GP3 | Digital out |
| Collector scale HX711 DOUT | GP4 | Digital in |
| Collector scale HX711 SCK | GP5 | Digital out |
| Reservoir scale HX711 DOUT | GP6 | Digital in |
| Reservoir scale HX711 SCK | GP7 | Digital out |
| Main supply valve (motorized, overflow shutoff) | GP10 | Digital out (relay) |
| Boiler refill solenoid (12V magnetic valve) | GP11 | Digital out (relay/MOSFET, DC coil) |
| Transfer solenoid (12V N/C, behind the booster pump) | GP12 | Digital out (opto-MOSFET module) |
| Boiler power relay | GP13 | Digital out (relay) |
| Pressure switch (main ↔ refill segment) | GP14 | Digital in, pull-up |
| Onboard LED (core-0 heartbeat) | GP25 | Digital out |

GP15-24 reserved/spare for future expansion. Boiler drain valve is manual
(hand-operated for cleaning) — no Pico GPIO, no firmware control path.

**Cooling fan**: no Pico GPIO at all — the fan is now permanently, physically
ganged to the boiler power relay (fan runs whenever the boiler relay is
energized, off when it isn't). No independent temperature-gated fan control is
possible or needed; `boiler_on()` in firmware doesn't need a separate fan
output the way the old (disabled) design anticipated.

## 3. Weight thresholds (draft — grams of water, post-tare)

Each scale is tared with the empty vessel on it (Phase 1), so these thresholds
are pure water-weight, not raw scale readings. Hysteresis bands prevent valve
chatter at the boundary.

| Vessel | Nominal capacity | EMPTY / LOW | FULL (target) | Notes |
|---|---|---|---|---|
| Boiler (1 gal ≈ 3785 g) | 3785 g | < 200 g | 3600 g (~95%) | `TOPOFF` refill triggers below ~3200 g during active distillation (mid-cycle top-off vs. cold-start full fill — same distinction the old MIN/MID/MAX logic made, now continuous) |
| Collector (3 gal ≈ 11356 g) | 11356 g | < 300 g | 10500 g (~92%) | Transfer opens once FULL **and** the reservoir has room for a batch (reservoir + 200 g ≤ reservoir FULL); it moves whatever fits (§7). Fixed overflow fault at 10800 g. |
| Reservoir (3 gal ≈ 11356 g) | 11356 g | LOW 3000 g (operator-adjustable, 0 = off) | 10800 g (~95%) | FULL = usable capacity (operator-adjustable): a transfer stops at FULL, and the next starts once there is room for a 200 g batch. Below LOW a transfer may start before the collector is FULL (§7). Fixed overflow fault at 11000 g. |

## 4. UART protocol (Pico ↔ ESP32)

UART lets us drop the old fixed 96-byte I2C JSON buffer/single-command-byte
scheme in favor of a simple newline-delimited text protocol — consistent with
the `TARE` / `CAL:<grams>` convention already validated in
`LoadCells/main.py`.

**Commands, ESP32 → Pico** (one per line). `RUN` and `STANDBY` are **not**
commands — in the old protocol RUN was just the PyPortal's idle heartbeat and
never triggered anything distinct on its own, so it's dropped. Both are now
reported back as *derived state* instead (see below):
```
START | STOP | STERILIZE | RESET
CLEAN | CLEAN:NEXT | CLEAN:CANCEL  # guided cleaning, see section 10 (CLEAN replaced EMPTY)
CLEAN:SKIP                         # bench testing only: end the current cleaning countdown
TARE:BOILER | TARE:COLLECTOR | TARE:RESERVOIR
CAL:BOILER:<grams> | CAL:COLLECTOR:<grams> | CAL:RESERVOIR:<grams>
ACK        # clears recoverable faults (see fault list below)
GET:LIMITS                         # request the current water-level setpoints
SET:<KEY>:<grams>                  # change one setpoint, e.g. SET:BOILER_FULL:3400
SET:<KEY>=<g>,<KEY>=<g>,...        # change several atomically (validated as a set)
RESET_LIMITS                       # restore default setpoints
```
Adjustable keys (`Pico/limits.py`): `BOILER_TOPOFF`, `BOILER_FULL`,
`COLLECTOR_EMPTY`, `COLLECTOR_FULL`, `COLLECTOR_RESUME` (after FULL pauses
distilling, it resumes only below this; at least 200 g above EMPTY and 200 g
below FULL; default 7875 g, 75% of FULL; added 2026-12-13),
`RESERVOIR_FULL` (the reservoir's usable
capacity for the transfer rule; shown as "Reservoir capacity" on the HMI),
`RESERVOIR_LOW` (early-transfer trigger, 0 = off; must be 200 g below
`RESERVOIR_FULL` when set), and `REFILL_TIMEOUT_S` (seconds, 10-1800; "Refill
timeout" on the HMI, adjustable since 2026-12-03 because how long a refill
takes depends on the supply pressure). They're
persisted to `limits.json` on the Pico. The hard safety limits are **not**
adjustable: the boiler overflow ceiling, the dry-tank heater floor and the
vessel capacities. Every change is validated against them: paired setpoints
need a gap of at least 200 g, `BOILER_FULL` must be at least 100 g below
overflow, `BOILER_TOPOFF` must be at or above the dry-tank floor, and FULL
setpoints can't exceed capacity. An invalid change is rejected and leaves all
values unchanged.

**Limits reply, Pico → ESP32** (one-off line after each `GET:LIMITS` / `SET` /
`RESET_LIMITS`, not part of the 1 Hz status stream):
```json
{"limits":{"boiler_topoff":3200,"boiler_full":3600,"collector_empty":300,
 "collector_full":10500,"collector_resume":7875,"reservoir_full":10800,
 "reservoir_low":3000,"refill_timeout_s":300,"clean_level":1900},
 "ok":true,"err":null}
```
On rejection, `ok` is false, `err` gives the reason, and `limits` shows the
unchanged values. `PicoLink` routes these lines to `last_limits`, not
`last_status`.

**Status, Pico → ESP32** (JSON per line, pushed at ~1 Hz from core 1):
```json
{"cmd":"START","state":"RUN","temp_f":172.4,"tds1_ppm":8,"tds2_ppm":11,
 "boiler_g":3550,"collector_g":10400,"reservoir_g":300,
 "valves":{"main":0,"refill":0,"transfer":1},
 "pressure_sw":true,
 "heater":1,
 "fault":{"tds1":false,"overflow":false,"refill_timeout":false,"valve_stuck":false,
          "collector_overflow":false,"reservoir_overflow":false,"transfer_leak":false,
          "transfer_stall":false,"controller":false,"sensor":false},
 "alert":{"tds2":false}}
```
Fill percentages aren't sent. The HMI computes them from `*_g` and the vessel
capacities in §3, which keeps the line short. The Pico's UART also uses
`txbuf=1024` plus a write-all loop, because rp2 `uart.write()` silently drops
whatever doesn't fit in the TX buffer (default is about 288 bytes including
the FIFO).

`cmd` is what the operator last sent; `state` is what the system is actually
doing right now, one of:
- `RUN` — actively distilling (`START`, downstream not full) or sterilizing (`STERILIZE`)
- `STANDBY` — commanded `START` but paused because the collector is at/above FULL, whatever the reservoir holds. If the reservoir has room the transfer drains the collector meanwhile (HMI: "STANDBY - transferring"), otherwise it waits for the reservoir to be drawn down ("STANDBY - no room"). Production resumes once the collector drops below RESUME (7875 g by default). Until 2026-12-13 it resumed as soon as the collector dropped below FULL, and on the live system the collector scale's reading wobbling around FULL switched distilling on and off; the gap between FULL and RESUME stops that.
- `STOPPED` — `STOP` or `RESET` (RESET reported `IDLE` before 2026-12-06)
- `CLEAN` — the guided cleaning sequence is running (section 10); the status
  line then carries `"clean": {"step", "phase", "left_s", "wait", "ready",
  "paused", "err"}`
- `FAULT` — any of the four recoverable faults below is latched
- `IDLE` — commanded `START` but not yet heating (e.g. boiler still filling)

`controller` latches when the control loop itself fails: an exception
in a pass, or a pass that doesn't finish within 5 s (`STALL_MS`, e.g. a sensor
read that never returns). On a stall, core 1 forces every output off and stops
sending status, so the ESP32 shows NO LINK and pushes an alert rather than
displaying frozen values. Added 2026-10-01 after core 0 stopped with the heater
on while core 1 kept re-sending its last status.

A failed sensor read (e.g. `HX711 not ready` after its 1 s timeout) forces
every output off and publishes that in the status (`state` FAULT, `heater` 0,
plus an `error` string), so the status never shows stale values. A single
glitch is retried on the next pass. `SENSOR_FAIL_PASSES` (5) consecutive
failures latch the `sensor` fault, which needs `ACK`. `error` also carries
the exception text for a `controller` fault.

`fault` entries are recoverable-halt conditions (need `ACK`); `alert` entries
(TDS-2) are informational only and never gate an actuator. The boiler drain
valve is manual (see §1) and never appears in status — it isn't Pico-controlled.

**Main supply valve** (water main → boiler) stays open for the entire
boiler-fill sequence, active only while commanded `START`; the refill valve
does the actual metering/on-off. The main valve force-closes on any of:
- boiler overflow (weight-based safety interlock)
- TDS-1 fault (halt distillation — no point admitting more source water)
- refill timeout (refill valve stuck open past its failsafe cap)
- **refill solenoid stuck** (see below — cross-checked via the pressure switch)
- the `STANDBY` condition (collector reached FULL, until it is below RESUME)
- collector overflow (fixed ceiling — e.g. transfer valve stuck closed or pump dead)
- reservoir overflow (fixed ceiling — e.g. transfer valve stuck open)
- transfer stall: with the transfer open, the collector hasn't dropped
  `TRANSFER_STALL_DROP_G` (100 g) within `TRANSFER_STALL_S` (180 s) of the last
  progress mark (pump dead, valve not opening, blocked line, empty pickup)
- transfer leak: with the transfer closed, the collector drops ≥300 g from its peak **and** the reservoir rises ≥150 g from its low point (weight-based)

All are checked every loop, independent of the normal fill/transfer state
machine, same as the other safety interlocks in Phase 5. The heater is
additionally protected against dry-tank operation (forced off below a
near-empty boiler-weight floor, regardless of command).

**Stuck-solenoid detection**: the pressure switch sits in the segment between
the main valve and the refill solenoid. With the main valve open, a closed
solenoid blocks flow and that segment builds static back-pressure (switch
trips); an open solenoid lets water flow through and relieves it (switch
doesn't trip). Every loop, while the main valve is open, the Pico compares
what it *commanded* the refill solenoid to be against what the pressure
switch says is *actually* happening:
- commanded closed, but no back-pressure builds (switch never trips) → solenoid stuck **open** — the original failure mode this was added for: a stuck-open solenoid would otherwise only be caught indirectly, after boiler weight climbs all the way to the overflow threshold.
- commanded open, but the switch still reads blocked/high-pressure → solenoid stuck **closed** — caught in seconds via this cross-check instead of waiting out the full 300 s refill timeout.

Either mismatch, confirmed over 3 consecutive loop passes (same debounce
pattern as the other conditions), latches a recoverable `valve_stuck` fault
that force-closes the main valve and heater, requiring `ACK`. The reading is
only meaningful while the main valve is open — with it closed there's no
source pressure to observe either way, so the check is skipped (not treated
as evidence of anything). **Switch polarity is a placeholder pending Phase 6
bench verification** (`PRESSURE_SW_ACTIVE_HIGH` in `Pico/main.py`).

## 5. Status

Phase 0 complete. All open items resolved:
- Cooling fan: physically ganged to boiler relay, no Pico control needed.
- Boiler drain valve: manual, hand-operated for cleaning only, no Pico control.
- Main supply valve: stays open through the fill sequence, force-closes on
  boiler overflow / TDS-1 fault / reservoir-full.

## 6. Bench test setup (pre-Phase 6 dry run)

A bench mockup validates the Phase 2 firmware logic without touching the real
distiller. Built on a **spare WQCS PCB** (fixed screw-terminal wiring left
over from the old system — its boiler-relay terminal happens to already be
GPIO16, matching the old `BOILER_POWER` pin), so the bench uses a different
GPIO assignment than the production pin map in §2. `Pico/main.py` has these
temporarily overridden with a "BENCH TEST PINS" comment block — **must
revert to the production pins before real deployment (Phase 6)**:

| Role | Production pin | Bench pin (spare PCB) |
|---|---|---|
| Boiler heater relay (red LED) | GP13 | **GPIO16** |
| Refill solenoid (relay) | GP11 | **GPIO10** |
| Pressure switch (relay's own contact) | GP14 | **GPIO11** |
| Main valve (green LED) | GP10 | **GPIO19** |
| Transfer valve (LED) | GP12 | **GPIO21** |
| Scales (boiler/collector/reservoir) | GP2/3, GP4/5, GP6/7 | unchanged |

The refill relay's dry contact also stands in for the pressure switch —
wired to reproduce a *healthy* solenoid (commanded closed → back-pressure /
commanded open → no back-pressure); can be deliberately miswired to provoke
the stuck-valve fault on purpose. The 3 real calibrated scales are used
as-is. TDS-1/TDS-2 (GP27/GP28) are temporarily tied to GND until the TDS
modules arrive (an unwired/floating ADC pin could otherwise spuriously trip
the latching TDS-1 fault); thermistor (GP26) can be left floating (harmless
— informational only, gates nothing). The ESP32 display (wired per §1/§2
above) stands in for the operator, sending commands and displaying status
once its firmware exists.

The refill timeout is operator-adjustable (LEVELS screen, 10-1800 s). Its
bench default is 90 s; the production default is **300 s** (tracked for Phase 6
with the other `prod:` values). An overfill is caught by the fixed boiler
overflow ceiling whatever the timeout is set to.

## 7. Transfer rule and collector/reservoir protection (added 2026-09-29)

- A transfer starts when the collector is FULL (or still above RESUME after
  reaching FULL, i.e. production is still paused) **and** the reservoir has room
  for at least a batch: `reservoir + 200 g ≤ reservoir FULL`
  (`TRANSFER_MIN_BATCH_G`, so the booster pump never cycles on a few grams). It
  **moves whatever fits**, stopping when the collector reaches EMPTY or the
  reservoir reaches FULL, whichever comes first; the next batch starts once the
  reservoir has been drawn down by a batch. Production pauses (STANDBY)
  once the collector reaches FULL, even while a transfer is draining it (user
  rule 2026-09-29), and resumes when the collector is below RESUME
  (2026-12-13).
- **History.** 2026-09-29 to 2026-12-02 a transfer waited until the reservoir
  could take the collector's *entire* contents. With a 9 gal reservoir that was
  fine; with the 3 gal reservoir (same size as the collector) a full collector
  only fit into a near-empty reservoir, so production sat in STANDBY. That rule
  in turn replaced an older reservoir LOW gate, which left a gap: with the
  reservoir between LOW and FULL, a full collector neither transferred nor
  paused production, and could overflow. The "reservoir capacity must hold a
  full collector" limit check went with the whole-collector rule.
- **Reservoir LOW, re-added 2026-12-02 as an early trigger, not a gate.** When
  the reservoir is below `RESERVOIR_LOW` (debounced), a transfer may also start
  before the collector is FULL, provided the collector holds at least
  `COLLECTOR_EMPTY + 200 g` (`TRANSFER_MIN_BATCH_G`) and the reservoir has room
  for a batch. It runs to collector EMPTY or
  reservoir FULL like any other transfer, and production continues meanwhile.
  It only ever adds a reason to transfer, so the old gap above can't return.
- The transfer is **blocked** while TDS-1, reservoir-overflow, transfer-leak or transfer-stall
  faults are latched, so suspect distillate or a suspect valve never moves water
  into the reservoir. A collector overflow does not block it, since transferring
  relieves the collector.
- **Pumped transfer (changed 2026-11-07).** The transfer was originally a
  gravity-fed motorized valve, so all protection was weight-based and untimed.
  It is now a 12V booster pump (own supply and pressure switch) feeding a 12V
  N/C solenoid on the transfer output, so the flow is fast enough to time. A
  stuck-closed valve or dead pump now shows up as a **transfer stall** (open,
  but the collector isn't dropping) long before a collector overflow;
  stuck-open still shows up as a transfer leak or a reservoir overflow. The
  stall fault closes the valve, which also stops the pump running dry.
  `TRANSFER_STALL_DROP_G`/`TRANSFER_STALL_S` are provisional until a real
  transfer is timed.
- **Collector EMPTY must sit above the pump inlet**, so the valve closes before
  the pump can draw air.
- **Solenoid coil heating (open question).** A 2-3 gal transfer keeps the
  solenoid energized for roughly 8-45 min, depending on the pump's real flow.
  Measure the coil temperature on a real transfer first. If it runs too hot,
  options are a PWM hold after pull-in (the opto-MOSFET module can do it at
  about 200-1000 Hz, with a flyback diode across the coil and a drive that
  respects the active-low opto input), a continuous-duty valve, or
  firmware open/rest cycling.
- Covered by host tests in `tests/test_control.py`, which run the real
  `Pico/main.py` control step against scripted weights.


## 8. Valve driver fail-safe: missing gate pull-down (found 2026-11-27)

**Required board change before the full system runs unattended** (together with the flyback diodes in §8a).

Each valve output (main GP19, refill GP18, transfer GP21) goes through one
opto-MOSFET channel. Schematic: [`docs/ODM.png`](docs/ODM.png) (one channel),
full board in [`docs/wqcs_v2.pdf`](docs/wqcs_v2.pdf) sheets 4-6. The PCB's net
names still show the old roles:

| GPIO | PCB net name (wqcs_v2) | Channel parts (opto / gate R / MOSFET / connector) | Current use |
|---|---|---|---|
| GP19 | BoilerDrainValve | U1 / R3 / Q1 / J4 (sheet 4) | Main supply valve (motorized) |
| GP18 | BoileRefillValve | U2 / R5 / Q2 / J5 (sheet 5) | Boiler refill solenoid |
| GP21 | SpareDriveCtrl | U3 / R11 / Q3 / J7 (sheet 6) | Transfer solenoid |

Every channel is identical; the walk-through below uses channel 1's parts.

```
VP5 ─ R4 1k ─ U1 LED (BPC-817) ─ D1 indicator LED ─ IN ◄─ Pico GPIO (active low)
VP12 ─ U1 collector;  U1 emitter ─ R3 499Ω ─ Q1 gate (IRF520)
Q1 drain ─ J4-2 (coil −);  J4-1 = VP12 (coil +);  Q1 source ─ GND
```

**Problem.** Nothing ties Q1's gate to ground. When the opto is off, the gate
floats. The design assumed a floating IN meant "valve off", but it doesn't:

- **Observed 2026-11-27:** with the Pico **removed** and 12 V applied, the
  refill solenoid, transfer solenoid and motorized main valve all
  **energized**. The likely cause is the 12 V step on the drain coupling
  through Q1's gate-drain capacitance onto the floating gate. With nothing to
  discharge it, the gate stays above the IRF520's 2-4 V threshold.
- A gate that was on stays charged when the opto turns off. So a Pico crash,
  reset, reflash or unplug while a valve is open can leave that valve open.
  For the main valve, that means uncontrolled water into the boiler.
- The opto's dark current (from VP12) also trickles onto the gate, which can
  slowly drift an "off" gate toward on.
- After reset, the RP2040/RP2350 pins come up as inputs with a weak
  (~50 kΩ) pull-down. That pull-down can let tens of µA through the opto LED.
  With no gate pull-down, even that trickle can charge the gate while the Pico
  boots.
- A gate that floats part-way on leaves Q1 in its linear region. Q1 then gets
  hot even though the coil still pulls in.

Firmware can't fix any of this, because in each case the Pico isn't driving the
pin. (`ActiveLowOutput` in `Pico/main.py` releases the pin, open-drain, to
turn a valve off. That is still correct: the 5 V LED string sits below the
3.3 V pin clamp, so a released pin doesn't light the opto.)

**Fix.** On each of the three valve channels, add **10 kΩ from the MOSFET
gate (pin 1) to GND (source, pin 3)**: Q1, Q2 and Q3. If a gate pad is hard
to reach, the same resistor can go from that channel's opto emitter (U1/U2/U3
pin 3) to GND instead; it works the same way through R3/R5/R11.
- Opto on: the gate still sees about 12 V × 10k / 10.5k ≈ 11 V, so Q1 is
  fully on.
- Opto off: the gate is pulled to 0 V within microseconds. Dark current and
  the reset pull-down then give only about 0.1 V.

**Before fitting:** with power off, measure gate (Q1 pin 1) to GND. About
10 kΩ means a pull-down is already there and the cause is something else.
Open circuit confirms the problem. **Quick confirmation with power on:** with
the Pico out and the valves energized, briefly hold 10 kΩ across gate to GND.
The valve should drop out immediately.

**Until it's fixed:** don't apply 12 V with the Pico removed. Treat a Pico
reset while a valve is open as "valve may still be open".

Verified by step 0 of `Phase2_BenchTest_Sequence.md`.

### 8a. Flyback diodes across the coil connectors (added 2026-11-28)

**Required board change.** The schematic has no clamp across J4/J5/J7. The
diode drawn inside the IRF520 symbol is the MOSFET's own drain-source diode,
and it does nothing against a coil's turn-off spike. Without a clamp, each
time a valve turns off:
- the coil voltage spikes until the IRF520 avalanches at about 100 V;
- that spike, and the ringing after it, travel on the ground shared with the
  Pico and the display. This can cause resets or UART garbage.

**Part:** a 1 A, 40 V Schottky: **1N5819** (through-hole) or **SS14**
(SMD, SMA). The 40 V rating is over three times 12 V, and the coil current
(0.5 A or less) flows through the diode only briefly at turn-off. A 1N4007
also works for plain on/off switching. Use the Schottky if the PWM hold in
§7 is ever added, because a slow diode heats up at 200-1000 Hz.

**Orientation (this matters):**
- **Cathode (band) → pin 1** (+12 V, VP12).
- **Anode → pin 2** (the MOSFET drain).
- Fitted backwards, the diode shorts 12 V to ground every time the MOSFET
  turns on. VP12 is unfused (F1 only protects VP5), so that would destroy
  the diode or the MOSFET, and possibly the supply.

**Placement:** across the valve's own terminals is best, because the
spike's current loop stays short and the wiring radiates less. Across
J4/J5/J7 on the board is fine for these cable lengths, and it fully
protects the MOSFETs.

| Connector | Load | Notes |
|---|---|---|
| J5 | Refill solenoid | Required. The solenoid closes a few ms slower; irrelevant here. |
| J7 | Transfer solenoid | Required. Same as J5. |
| J4 | Motorized main valve | Harmless if the polarity is right, and it absorbs motor switching noise. The valve has its own electronics, so this is margin rather than essential. Skip it only if the valve relies on polarity reversal, which one MOSFET can't do anyway. |

**Check:** step 0 of `Phase2_BenchTest_Sequence.md`. Each valve should turn
off cleanly, with no Pico or display reset and no burst of display link
errors.

## 9. Power distribution and powering the ESP32 display (from `docs/wqcs_v2.pdf`, 2026-11-28)

**As built (sheet 2):**

```
J13 (12 V in) ─ VP12 ─┬─ MP1584EN buck (U4) ─ VBUS ─ F1 PTC ─ VP5 ─┬─ D4 PMEG2020 Schottky ─ Pico VSYS
                      └─ valve coils (J4/J5/J7)                    ├─ opto LEDs R4/R8/R12 (3 valve channels)
                                                                   ├─ TDS connectors J10, J11 (pin 3)
                                                                   ├─ J12 pin 4 (boiler power / cooling fan connector)
                                                                   └─ power LED D5 via R2 1k
```

**As reworked (2026-12-03):** the display is fed from VBUS, ahead of F1, so
F1 only carries the Pico and the small VP5 loads:

```
MP1584 (U4) ─ VBUS (5.0 V) ─┬─ F1 PTC ─ VP5 (~4.9 V) ─ D4 ─ Pico VSYS, opto LEDs, TDS, J12, D5
                            └─ jumper ─ Schottky (R9's place) ─ J14-2 ─ display P1-1 VIN (~4.6 V)
```

- **History:** VP5 was originally set to 3.7 V (the MP1584 output), despite
  its name. The Pico saw about 3.35 V on VSYS after D4, which is fine (VSYS
  accepts 1.8-5.5 V). Since 2026-12-03 VBUS is 5.0 V (see the rework below).
- At 3.7 V each opto LED got only about 0.7 mA, from
  (3.7 − ~1.2 V opto − ~1.8 V indicator LED) / 1k. That's enough to switch,
  but well below the ~1.8 mA it gets at 5 V.
- The old PyPortal connector J14 carries GND (pin 1), GP0 = Pico UART TX
  (pin 3) and GP1 = Pico UART RX (pin 4). As designed, pin 2 reached 3V3
  through R10 (0 Ω) and R9 (not fitted, DNP), with 4.7k I2C pull-ups R6/R7 on
  pins 3/4. So J14 provides no power as built.

**Powering the ESP32-2432S032C display from this board.** The display needs
5 V: its onboard 3.3 V regulator needs about 4.3-4.4 V or more in, so
**3.7 V is too low**. The rework turns J14 into the display cable (power + UART):

```
                 before                               after
3V3 ─ R10 0Ω ─┬─ R9 (DNP) ─ J14-2      VBUS ─ jumper ─┬─ D (Schottky, in R9's place) ─ J14-2
              ├─ R7 4.7k ─ J14-4                      │  anode ◄ node    cathode ► J14-2
              └─ R6 4.7k ─ J14-3                      (R10, R6, R7 removed)
```

**Rework steps** (R6, R7 and R10 already removed, 2026-11-28):
1. **R10 must stay off.** It tied the R9/R6/R7 node to 3V3. If the node gets
   wired to VP5 with R10 fitted, VP5 shorts straight onto the Pico's 3V3 rail.
2. **Fit a Schottky diode in R9's place:** anode on the node side (the former
   R10/R6/R7 junction), cathode toward J14 pin 2.
   - Use a **≥1 A Schottky**, e.g. PMEG2020EH (the same part as D4, 2 A,
     SOD-123F; it may sit at an angle across R9's pads), or an SS14 / 1N5819.
   - **Not** a BAT54 or 1N4148. Those are 200-300 mA parts, and the display
     peaks at about 0.5-0.8 A with WiFi bursts and the speaker.
   - Check that the J14 pin 2 trace can carry ~0.5 A. It was routed for a
     PyPortal 3.3 V feed, so it's probably fine.
   - What the diode buys: like D4 does for the Pico, it stops the display's
     USB 5 V from back-feeding VP5 when the display is plugged into a
     computer for flashing.
3. **Wire VBUS to the node** (changed 2026-12-03; it was first wired to VP5).
   R10's empty node-side pad is a convenient spot. The other end goes to
   VBUS, **ahead of F1**: F1 pin 1 or the MP1584's +Vout (U4 pins 5/6). See
   step 7 for why not VP5.
4. **Before powering:** with power off, measure VP5 to 3V3. It must **not**
   be continuous; expect a few hundred Ω to kΩ through the loads. Measure
   VBUS to J14 pin 2: it should read as a diode, conducting from VBUS to J14 pin 2 only.
5. **Set the MP1584 to 5.0 V** (measure VBUS). Unplug the Pico, the
   display and any modules first; the trimpot is touchy, so turn it slowly.
   With the display fed from VBUS, 5.0 V cold-starts it reliably (verified
   2026-12-03). P1 sees about 5.0 − ~0.4 (diode) ≈ 4.6 V, enough for the
   display's AMS1117s.
   - **History.** With the display fed from VP5 (through F1), 5.2 V
     (2026-11-30) reset-looped on board power alone: the screen flashed every
     2-3 s. With USB plugged in it booted, and it kept running after USB was
     removed; a power cycle brought the loop back. Raising to 5.4 V was
     planned, but the real cause was F1 (step 7).
   - Pico VSYS sees about 4.6 V after F1 and D4.
   - The opto LEDs get ~1.7 mA.
6. **Check everything else on VP5 accepts 5 V:** the TDS modules (J10/J11)
   and whatever is plugged into J12. Parts rated to 5.5 V are fine.
7. **F1 can't carry the display (found 2026-12-03).** F1 is marked "1005",
   which isn't a hold-current code, and its part number isn't on the
   schematic. Measured: **0.5 V across F1** the moment the display started,
   so it's roughly 1 Ω, a low-current PTC. That drop at start-up was the
   cause of the reset loop. Shorting F1 cured it, and so did feeding the
   display from VBUS ahead of F1 (the chosen fix, step 3).
   - F1 now carries only the Pico and the VP5 loads (~0.1 A), which it can handle.
   - The display branch has no fuse of its own; a short in the display cable is
     limited only by the MP1584's internal current limit. For proper
     protection, add a ≥1.1 A hold PTC (e.g. Bourns MF-MSMF110 / Littelfuse
     1206L110) in series with the diode.
   - If F1 is ever made to carry the display again, replace it with a ≥1.1 A
     hold PTC first.
8. *Optional:* a **1000 µF (low-ESR, ≥10 V) capacitor directly across the
   display's P1-1 (VIN) and P1-4 (GND)** for extra margin on start-up and
   WiFi current bursts. No longer needed for a cold start once F1 was out of
   the path. Keep the 5 V and GND wires short and thick.
9. After the change, rerun step 0 of `Phase2_BenchTest_Sequence.md` (the
   valve fail-safe). The opto drive current has changed.

**J14 → display cable** (verified against the vendor schematic,
[`docs/ESP32-2432S032/`](docs/ESP32-2432S032/)). The two ends use
different connectors: J14 is a JST PH (2.0 mm, B4B-PH-K-S); the display's
P1 and P3 are 1.25 mm 4-pin (HC-1.25-4PWT). So the cable is made up wire by
wire, and it splits at the display end:

| J14 pin | Signal (WQCS board) | Display pin | Display signal |
|---|---|---|---|
| 1 | GND | **P1-4** (and a second wire to **P3-4**, optional) | GND |
| 2 | 5 V (VBUS through the Schottky in R9's place) | **P1-1** | VIN (5 V in) |
| 3 | GP0 = **Pico UART0 TX** | **P3-3** | IO35 = **display RX** (`rx=35`, `pico_link.py`) |
| 4 | GP1 = **Pico UART0 RX** | **P3-2** | IO22 = **display TX** (`tx=22`) |

- TX crosses to RX in both directions. J14-4 goes to **P3-2**, not P3-4;
  P3-4 is ground.
- **Leave unconnected:**
  - P3-1 (IO21).
  - **P1-2 / P1-3.** These are TX/RX in the same positions as on P3, but
    they're the ESP32's UART0. They carry the MicroPython console and boot
    messages, and they're wired through 100 Ω (R5/R6) to the board's CH340
    USB-serial chip, which actively drives the RX line. The Pico's TX would
    fight it, and flashing over USB uses the same lines.
  - **All of CN1.** **CN1 pin 1 is the 3.3 V rail.** 5 V there would go
    straight onto the ESP32's 3.3 V supply.
- The firmware already uses these pins on both ends (Pico GP0/GP1, display
  IO22/IO35), so no firmware change is needed.

**Display power path** (vendor schematic, MCU sheet):
- **P1 VIN → Q1** (AO3401, a P-channel MOSFET with its gate grounded:
  reverse-polarity protection only) → the display's 5 V node.
- **USB VBUS → D1** (1N5819W Schottky) → the same 5 V node.
- 5 V node → **U8, a power-bank chip** (battery charger plus 5 V booster for
  the optional battery on P5; its pinout matches the IP5306, though the
  sheet doesn't name the part) → two AMS1117-3.3 regulators (ESP32 and TFT).
- With no battery fitted, U8 only passes VIN through. If VIN sags at
  start-up, it drops its output and the ESP32 resets. That's the reset loop
  described in step 5; the sag came from F1 (step 7).
- **The battery connector (P5) is not an alternative feed** (tried
  2026-12-02). P5 goes to U8's BAT pin. Fed there, U8 waits for a press of
  the board's KEY button before starting its booster, so the display never
  cold-starts by itself.
- **Q1 does not block reverse current.** Once on, its channel conducts both
  ways (TI SLVAE57, *Basics of Ideal Diodes*). With the WQCS board
  unpowered and the display on USB, the path USB → D1 → Q1 → P1 VIN → J14-2
  would try to power VBUS, VP5, the Pico and the rest of the controller. The
  Schottky in R9's place is what blocks this, so **keep it**.

**UART lines without R6/R7.** UART doesn't need pull-ups, since both TX pins
actively drive the line. The one side effect: while the Pico reboots, its TX
pin (J14 pin 3) floats. The ESP32's RX is GPIO35, which is input-only with
no internal pull-up, so it may pick up a few garbage bytes. Both firmwares
already discard lines that fail to parse (`pico_link.py`, `Pico/main.py`),
so at worst the display's link-error count goes up. If that's a nuisance,
add a 4.7-10k pull-up from J14 pin 3 to 3V3. With R10 removed, that pull-up
needs its own connection to 3V3, such as Pico pin 36.

If anything on VP5 ever has to run at a lower voltage, use a second MP1584
module set to 5 V, fed from VP12, just for the display.

## 10. Guided cleaning (CLEAN mode, added 2026-12-06)

The touchscreen's **CLEAN** button (it replaced **EMPTY**, which only parked
everything once the boiler drain valve became manual) opens the cleaning
screen. The sequence runs on the Pico (`Pico/clean.py`). Steps that need the
operator wait for **NEXT**; timed steps advance by themselves. Each time a step
needs someone, the touchscreen chimes and the phone gets an alert.

| Step | Pico | Advances when |
|---|---|---|
| 1 Lower | Distills normally with **no refill**, so the boiler boils down to the **cleaning level** (set on the cleaning screen, default 1900 g, about half the 1 gal boiler, just above the scale line). Fills up to it if it starts lower. Normal transfers continue (still good water). Start it at least 24 h before descaling. | Boiler at the cleaning level; then waits: *remove charcoal filter, NEXT*. |
| 2 Heat | Heater on until the thermistor reads **120 F**, then off. | 120 F; then waits: *add descaler, replace cover, NEXT*. |
| 3 Descale soak | Everything off, **24 h**. | Timer. |
| 4 Drain | Everything off. Drain and vacuum by hand. | NEXT, accepted only once the boiler reads empty (≤ 200 g). |
| 5 Vinegar | Operator fills 50:50 water/vinegar **by hand** to the cleaning level, NEXT, then **12 h** soak. | Timer. |
| 6 Drain | As step 4. | NEXT once empty. |
| 7 Sanitize | Refills to boiler FULL, heater on; the **30 min** timer starts once the thermistor reads **≥ 205 F**. Charcoal filter still out. | Timer; then waits: *replace charcoal filter, open relief valve, NEXT*. |
| 8 Flush | Normal distilling with refill. The relief valve drains the flush water; the **transfer is blocked** and the TDS-1 fault is suspended. | TDS-1 **< 30 ppm for 60 s**; then waits: *close relief valve, NEXT*, which switches to normal `START`. |

- **Transfers are blocked from step 2 on**, so descaler, vinegar, sanitize
  and flush water can't reach the reservoir.
- All normal protection stays active (overflow ceilings, leak, sensor,
  dry-tank floor). A fault holds the cleaning step; heating time spent faulted
  doesn't count toward the heat timeout.
- **No boiler temperature** in steps 2 and 7 (before steaming): the heater
  stays off and the screen and phone say so; it carries on once the thermistor
  reads. Heater on for **60 min** without reaching the target latches the
  `clean_heat` fault.
- **Progress survives restarts** (`clean.json` on the Pico): soak timers carry
  on; steps that drive outputs come back **paused** until NEXT. The Pico has no
  clock, so time switched off isn't counted (a soak only gets longer). STOP,
  START, STERILIZE or RESET leave CLEAN mode but keep the progress; CLEAN
  resumes it, paused. CANCEL (pressed twice) discards it.
- Calibration (TARE/CAL) is disabled while cleaning. The phone shows the step
  and time left but can't send CLEAN commands.
- The temperatures, times and the 30 ppm target are constants in
  `Pico/clean.py` (mirrored in `ESP-S32CI/cleaning.py` for the screen text).
