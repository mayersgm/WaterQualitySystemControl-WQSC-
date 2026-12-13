# WQCS — Water Quality Control System

## What this is
A water distillation control system: a 1 gal boiler distills into a 3 gal
collector jar, a booster pump transfers batches to a 3 gal reservoir, and a
self-contained distribution pump serves the outlet. Levels are measured by
**weight** (three load-cell scales), not float switches.

Two controllers, linked by UART (JSON status stream + text commands):
- **Raspberry Pi Pico 2** (`Pico/`, MicroPython) — the controller. Runs the state
  machine and all interlocks: main supply valve, boiler refill solenoid, transfer
  solenoid, boiler power relay (cooling fan is ganged to it), pressure switch
  (refill solenoid stuck-open/closed check), 3 × HX711 scales, boiler thermistor,
  TDS-1 (distiller output) and TDS-2 (outlet, monitoring only). Guided boiler
  cleaning is `Pico/clean.py`; operator limits are `Pico/limits.py`.
- **ESP32 touchscreen, ESP32-2432S032C "CYD"** (`ESP-S32CI/`, LVGL MicroPython) —
  HMI only, no control logic. Touch UI, calibration, cleaning screen, alarm chime,
  and phone access over home WiFi (web page + push alerts). Custom firmware build:
  [ESP-S32CI/BUILD.md](ESP-S32CI/BUILD.md).

Start with [Phase0_Design.md](Phase0_Design.md) — the current design: BOM, pin
map (§2, the boxed "current wiring" table is authoritative), weight thresholds,
UART protocol, transfer rules, valve-driver fail-safe and flyback diodes (§8/§8a),
power distribution (§9), CLEAN mode (§10).

**Legacy (pre-2026-09, do not extend):** the root `code.py` (PyPortal HMI),
`main.py` and `I2C_Responder.py` (old Pico I2C responder), and
[System_Analysis.md](System_Analysis.md) describe the old float-switch/I2C system
that this design replaced. `LoadCells/` is the early load-cell prototype.

## Repo layout
- `Pico/` — controller firmware. `ESP-S32CI/` — HMI firmware.
- `tests/` — host tests with a fake Pico (`fake_pico.py`). Run from the repo root:
  `python3 -m unittest discover tests` (147 pass as of 2026-12-13). Don't use
  `pytest` from the root: the legacy `code.py` shadows Python's `code` module and
  pytest crashes on startup.
- `tools/` — `esp_deploy.py`, `serial_log.py`, `scale_monitor.py`, `wqcs_logger.py`
  (+ `wqcs-logger.service`, the Pi's WiFi status logger), and CAD helpers
  (`cad_render.py`, `cad_inspect.py`).
- `CAD/` — CadQuery scripts (`wqcs_case_v2.py`, `wqcs_transfer_box.py`,
  `wqcs_display_v2.py`, `wqcs_fit_test.py`, `JARS/jar_lid.py`) and their STEP/STL
  outputs. Run with `~/venvs/cad/bin/python <script>`.
- `docs/` — main PCB v2 schematic (`wqcs_v2.pdf`), display docs, and
  `WQCS_User_Guide.html`, the household guide (published as a claude.ai page from
  the user's Pro account; republish it there after editing).

## Current status (as of 2026-12-11)
- **LIVE: the system is installed and running** (reported 2026-12-11). Treat
  firmware changes as changes to a running water system: flash only from the
  basement Mac, and check the effect on the live unit before and after.
- **Firmware:** Phases 0-3 and Milestones 1-2 are written and pass the host
  tests: scale-based state machine, ESP32 touchscreen HMI, phone monitoring and
  control with push alerts, fail-safes (loop stall, sensor errors), capacity-based
  batch transfers, 3 gal vessels, and CLEAN mode (guided 8-step boiler cleaning,
  replaced EMPTY; added 2026-12-06). HMI crash fixes from the 2026-12-08 bench run
  (alarm callback race, spliced UART lines, LEVELS memory) are in.
- **Hardware tests:** [Phase2_BenchTest_Sequence.md](Phase2_BenchTest_Sequence.md)
  is complete (2026-12-11). **CLEAN mode is untested on the hardware by choice:**
  it will be tested the first time the boiler needs cleaning (it drives the heater:
  120 F and ≥ 205 F steps, so run it attended).
  [Milestone2_TestChecklist.md](Milestone2_TestChecklist.md) is not ticked off.
  The solenoid coil-heating question (long transfers, Phase0_Design.md §7) is
  still open.
- **Limits:** production values. `DEFAULT_LIMITS` in `Pico/main.py` was set to
  the production numbers and flashed to the Pico (and the display updated) from
  the basement Mac earlier the week of 2026-12-07; the repo copy matches as of
  2026-12-11. Host tests use their own bench limits (`tests/fake_pico.py`
  `TEST_LIMITS`), not the firmware defaults.
- **LEVELS screen (operator limits) changed 2026-12-08 to save display memory:**
  tap a row to select it, then one large -/+ pair at the bottom adjusts the
  selected row by its step (replaced 14 per-row -/+ buttons that could crash the
  display on Save). CAL/LEVELS/CLEAN screens load on open and unload on close.
- **Hardware:** main PCB v2 is built, with hand reworks (valve gate pull-downs,
  flyback diodes, display power from VBUS). Enclosure v2, the display case and the
  transfer box are designed, with STLs exported. **Jar lid** for the 3 gal vessels
  (`CAD/JARS/jar_lid.py`, 143 mm: 1/4" push-fit bulkhead inlet in the centre, 1 mm
  air vent, TPU gasket and a 1:1 silicone-gasket cutting template) is printed in
  Creality Hyper PETG and fits (2026-12-09). It printed cleanly only after a
  +0.05 mm Z-offset; K1 Max slicer presets are in `CAD/JARS/slicer/`.

## Next steps
0. **FLASH PENDING, basement Mac: collector RESUME change (commit 5b3461c,
   2026-12-13; not yet on the live unit).** Distilling paused at collector FULL
   now resumes only below a new `collector_resume` limit (default 7875 g, 75%
   of FULL; LEVELS row "Collector RESUME"), because scale noise around FULL was
   cycling the heater. Steps:
   1. Let iCloud finish syncing; check `git log -1` shows 5b3461c or later and
      `python3 -m unittest discover tests` passes (147).
   2. Pico: copy `Pico/main.py` and `Pico/limits.py` (the only Pico files
      changed). The Pico boots STOPPED, so press START afterwards.
   3. Display: `python3 tools/esp_deploy.py settings.py`.
   4. Check: LEVELS shows "Collector RESUME" at 75% of the saved FULL (the
      live `limits.json` has no RESUME yet, so the Pico derives it) and all 8
      rows fit above the -/+ buttons (rows were shrunk from 23 to 20 px).
      Then watch one fill: STANDBY at FULL, RUN again only below RESUME.
   5. No commits from the basement Mac; delete this step from the main Mac
      once the user confirms the flash.
1. **Raspberry Pi 4 logger:** set up the Pi (Raspberry Pi OS Lite, SSH, home WiFi,
   reserved address), then install `tools/wqcs_logger.py` with
   `tools/wqcs-logger.service` (install steps in the service file; the user name
   there is assumed `pi`). It polls the display's read-only `GET /status` every
   5 s into daily CSVs in `~/wqcs_logs`. Logs reach Claude by copying them into
   `logs/` in this folder (gitignored). Use them for items 2 and 3.
2. **CLEAN sanitize temperature:** `STEAM_TEMP_F = 205` (`Pico/clean.py`, mirrored
   in `ESP-S32CI/cleaning.py`) can never be reached: the boiler reading tops out
   around 196 F (user, 2026-12-11). Set it a few degrees below the boiling plateau
   seen in the logged `temp_f`, update tests, flash before the first cleaning, and
   update the user guide's step 7 ("205 F").
3. Settle the provisional firmware values from logged data: transfer stall
   (`TRANSFER_STALL_DROP_G`/`_S`, from measured transfer rates) and the
   pressure-switch settle time on mains pressure (`VALVE_SETTLE_S`).
4. Work through [Milestone2_TestChecklist.md](Milestone2_TestChecklist.md) on the
   live system where it's safe to do so, and settle the solenoid coil-heating
   question from a real transfer.
5. CLEAN mode: first real run when the boiler needs cleaning, attended (monthly,
   Friday to Sunday; see the user guide).
6. Next main PCB (v3): [PCB_v3_Checklist.md](PCB_v3_Checklist.md) — v2 hand
   reworks to make part of the design, open fixes, and the DS18B20 temperature
   input for TDS compensation.

## Two Macs, iCloud and git
- This working copy lives in iCloud Drive (`PythonProjects/WQCS`) so both Macs can
  open it. The old location `~/Library/Mobile Documents/com~apple~CloudDocs/Python/PYPico_WLCS/Pico/WQCS`
  is legacy.
- GitHub `mayersgm/WaterQualitySystemControl-WQSC-`, branch `main`, is the source
  of truth.
- Roles: the **main Mac** is the only one that commits/pushes. The **basement Mac**
  is for flashing the Pico/ESP32 and in-circuit tests — no commits or pushes from
  there (no SSH key on it). If work does get committed there, check `git log` and
  `git branch` from the main Mac before pushing (2026-12-06: CLEAN mode arrived
  that way on a local `clean-mode` branch and was merged from here).
- Firmware flashed from the basement Mac must also be saved in this folder, so
  the main Mac sees and commits it: on 2026-12-11 the production
  `DEFAULT_LIMITS` were on the Pico but this folder still had the bench values
  (re-entered here from the `prod:` comments). Before flashing, check
  `git status` shows the change.
- The git author identity is set in this repo's `.git/config` (2026-12-06), so it
  is the same on both Macs.
- iCloud can create `"<name> 2"` conflict copies, including inside `.git` (e.g.
  `.git/index 2`), if both Macs touch the folder at once. Work from one Mac at a
  time and let iCloud finish syncing before switching. If git acts strangely,
  look for `* 2*` files under `.git` (names that merely contain a 2026 date are
  not conflicts).
- Push access is via a dedicated SSH key/host alias (`github-mayersgm` in
  `~/.ssh/config`, key `~/.ssh/id_ed25519_mayersgm`) — separate from the user's
  other GitHub identity (`github-lohae` alias). Don't touch the `github-lohae`
  config when working here.

## Session commands
- `/checkpoint [% remaining] [next step]` — saves current position/decisions to memory, reports uncommitted git state, and returns a ready-to-paste `/compact keep: ...` line. User-level command, defined in `~/.claude/commands/checkpoint.md` (available in all projects).
