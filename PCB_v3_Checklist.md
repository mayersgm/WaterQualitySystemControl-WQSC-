# WQCS main PCB — next revision checklist

Things to build into the next main WQCS PCB, after the current board
(`docs/wqcs_v2.pdf`). Background and measurements are in `Phase0_Design.md`
§8, §8a and §9.

## A. Reworked by hand on the v2 board — make them part of the design

All four were verified 2026-12-03 in a full system simulation with VBUS at
5.0 V.

- [ ] **10 kΩ gate pull-downs on Q1, Q2 and Q3** (the valve MOSFETs), gate to
  GND. Without them the gate floats and a valve can turn on, or stay on,
  with the Pico removed or resetting (§8).
  - Apply the same rule to every output driver, including the boiler relay
    driver: each one must be off when the Pico is absent.
- [ ] **Flyback Schottky across each valve connector** (J4, J5, J7):
  SS14 or 1N5819, cathode to pin 1 (VP12), anode to pin 2 (drain) (§8a).
  - Mark the band clearly on the silkscreen. Fitted backwards, the diode
    shorts VP12.
- [ ] **J14 as the display's power and UART connector** (§9):
  - Delete R10 (3V3 link) and the I2C pull-ups R6/R7.
  - Fit a ≥1 A Schottky (SS14 / PMEG2020EH) where R9 was, cathode toward the
    display. It blocks the display's USB 5 V from back-feeding the board.
  - Feed it from **VBUS, ahead of F1** (see B).
  - Pinout: 1 GND, 2 5 V, 3 Pico GP0 (TX), 4 Pico GP1 (RX).
- [ ] **VBUS set to 5.0 V** (MP1584 output). Note the setpoint on the
  silkscreen or schematic. The display cold-starts reliably at this voltage
  when fed ahead of F1.

## B. Found on v2, not yet fixed — new for the next board

- [ ] **Display power branch off VBUS, ahead of F1.** This is how v2 is
  wired now, by jumper. On v2, F1 (about 1 Ω) dropped 0.5 V when the display
  started, which caused the start-up reset loop.
- [ ] **A fuse in the display branch:** a resettable fuse that holds at least
  1.1 A (Bourns MF-MSMF110, Littelfuse 1206L110 or similar), in series with
  the display diode. On v2 that branch is protected only by the MP1584's
  internal current limit.
- [ ] **Give F1 a part number on the schematic.** v2's F1 is marked "1005",
  which isn't a rating code, and its hold current is unknown.
  - Size it for what it feeds: Pico, opto LEDs, TDS modules, J12 (~0.1-0.3 A).
  - Choose one with low resistance (≤0.2 Ω).
- [ ] **Fuse VP12** (12 V input and valve coils). It's unfused on v2, so a
  reversed flyback diode or a shorted coil goes straight to the supply.
  Choose a fuse sized for the coils plus the MP1584's input.
- [ ] **Route the GPIOs to the current pin map** (`Phase0_Design.md` §2,
  `Pico/main.py`). v2's net names come from the old design; the hardware
  was rewired around them. Check every net, in particular:
  - the scales on GP2-7 (HX711 DOUT/SCK in pairs);
  - the boiler relay on **GP11**;
  - the pressure switch on **GP13** (pull-up, switch to GND);
  - the valves on GP19 (main), GP18 (refill), GP21 (transfer);
  - **GP16/GP17 kept free** for the TDS temperature sensor (C).
- [ ] **Display connectors that match the display.** The display uses
  1.25 mm 4-pin connectors (power on P1, UART on P3). Choose one of:
  - two matching connectors on the board, so a plain cable runs to each;
  - one connector, and a cable that splits at the display end (as now).
  Either way, the UART stays on the display's P3 (IO22/IO35). The UART0 pins
  on P1 belong to the display's USB-serial chip.
- [ ] *Optional:* a 4.7-10 kΩ pull-up from GP0 (Pico TX) to 3V3. It keeps
  the display's RX line quiet while the Pico reboots (§9, "UART lines
  without R6/R7").
- [ ] *Optional:* footprint for a 1000 µF bulk capacitor at the display power
  connector. It wasn't needed once F1 was out of the path, but it's cheap
  margin.
- [ ] **Test points:** VBUS, VP5, the display 5 V after the fuse and diode,
  VP12, GND.

## C. Optional — later, after installation

- [ ] **Temperature input for TDS compensation.** The firmware already
  reserves GP16/GP17 (I2C0) for an SHT31. On the board, add a 4-pin header
  (3V3, GND, SDA, SCL) with 4.7 kΩ pull-ups to 3V3.
  - Note: TDS compensation needs the **water** temperature where the probe
    sits. The SHT31 is an air temperature and humidity sensor. A waterproof
    DS18B20 probe (1-Wire: one GPIO plus a 4.7 kΩ pull-up) measures the
    water directly.
  - To keep both options open, wire the header so it also suits a DS18B20 on
    GP16, and fit the pull-up on that line.
  - Firmware work is needed either way: read the sensor and apply the
    compensation (usually about 2 % per °C, referenced to 25 °C).
