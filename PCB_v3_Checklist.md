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
  - **GP16 kept free** for the DS18B20 TDS temperature sensor (C); GP17 spare.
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

- [ ] **Temperature input for TDS compensation: a DS18B20 clamped to the
  tube** (decided 2026-12-03).
  - **Sensor:** a waterproof DS18B20 probe in a stainless sleeve (typically
    6 mm × 30-50 mm), bare-wire version: red = 3V3, black = GND,
    yellow = data. The stainless grade doesn't matter, because the probe
    stays outside the tube.
  - **Mounting:** on the stainless tube between the distiller and the
    collector, as close to the TDS-1 probe as possible.
    - Lay the probe **lengthwise along the tube** for the longest line of
      contact, with thermal paste.
    - Hold it with two cable ties or a hose clamp.
    - Cover the probe and about 5 cm of tube on each side with foam pipe
      insulation, so room air doesn't pull the reading down.
    - Calibrate once against a thermometer in the collector's inlet stream,
      and note the offset.
  - **Board:** a 3-pin header (3V3, GND, DATA) with DATA on **GP16** and a
    **4.7 kΩ pull-up from DATA to 3V3**. Power it from 3V3, not 5 V, so the
    data line stays at the Pico's logic level. 1-Wire is fine over the few
    metres of cable to the tube.
  - **GP17 becomes spare.** It was reserved with GP16 as I2C0 for the SHT31,
    which was dropped: it measures air, not the water.
  - **Firmware (later):** read it with MicroPython's built-in `onewire` and
    `ds18x20` modules. A conversion takes 750 ms, so start one per status cycle
    and read it on the next. Then apply the compensation (usually about
    2 %/°C, referenced to 25 °C). Also update the SHT31 reservation comments in
    `Pico/main.py` and `Phase0_Design.md` §2.
  - **Limits:** the distillate is only a trickle, so between drops the
    reading lags and drifts toward room temperature. At distilled-water TDS
    levels (under ~10 ppm), a few degrees of error moves the reading by a
    fraction of a ppm. Compensation is a nice-to-have.
