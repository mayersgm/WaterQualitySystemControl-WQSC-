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
  `python3 -m unittest discover tests` (127 pass as of 2026-12-06). Don't use
  `pytest` from the root: the legacy `code.py` shadows Python's `code` module and
  pytest crashes on startup.
- `tools/` — `esp_deploy.py`, `serial_log.py`, `scale_monitor.py`, and CAD helpers
  (`cad_render.py`, `cad_inspect.py`).
- `CAD/` — CadQuery scripts (`wqcs_case_v2.py`, `wqcs_transfer_box.py`,
  `wqcs_display_v2.py`, `wqcs_fit_test.py`, `JARS/jar_lid.py`) and their STEP/STL
  outputs. Run with `~/venvs/cad/bin/python <script>`.
- `docs/` — main PCB v2 schematic (`wqcs_v2.pdf`), display docs.

## Current status (as of 2026-12-06)
- **Firmware:** Phases 0-3 and Milestones 1-2 are written and pass the host
  tests: scale-based state machine, ESP32 touchscreen HMI, phone monitoring and
  control with push alerts, fail-safes (loop stall, sensor errors), capacity-based
  batch transfers, 3 gal vessels, and CLEAN mode (guided 8-step boiler cleaning,
  replaced EMPTY; added 2026-12-06).
- **Hardware:** main PCB v2 is built, with hand reworks (valve gate pull-downs,
  flyback diodes, display power from VBUS). Enclosure v2, the display case and the
  transfer box are designed, with STLs exported. Jar lid for the 3 gal vessels is designed (`CAD/JARS/`, 1/4" push-fit
  bulkhead inlet in the centre, 1 mm air vent, printable TPU gasket and a 1:1
  silicone-gasket cutting template); its thread pitch is still unverified — print
  the TEST_RING first.
- **Not yet run on the hardware:** CLEAN mode, the
  [Phase2_BenchTest_Sequence.md](Phase2_BenchTest_Sequence.md) checks and the
  [Milestone2_TestChecklist.md](Milestone2_TestChecklist.md) checks. The solenoid
  coil-heating question (long transfers, Phase0_Design.md §7) is still open.

## Next steps
1. Bench-test CLEAN mode on the hardware (it drives the heater: 120 F and ≥ 205 F
   steps), then the Phase 2 and Milestone 2 checklists.
2. Jar lid: print the test ring, measure the bulkhead union, then print the lid.
3. Next main PCB (v3): [PCB_v3_Checklist.md](PCB_v3_Checklist.md) — v2 hand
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
