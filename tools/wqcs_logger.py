#!/usr/bin/env python3
"""Log the live WQCS system over WiFi: one CSV row per poll, one file per day.

Reads the ESP32 display's read-only GET /status (the same data the WQCS phone
app shows). It never sends commands and needs no PIN; it puts no load on the
Pico, and polls every 5 s (the phone app polls every 2 s).

Usage:
    python3 tools/wqcs_logger.py [--url http://192.168.50.140/status]
                                 [--dir ~/wqcs_logs] [--every 5]

Runs until stopped (Ctrl-C or SIGTERM). Written for the Raspberry Pi 4 as a
systemd service: see tools/wqcs-logger.service. Python 3 standard library only.

Each row: local time, then link/WiFi health, state, heater, temperatures, TDS,
weights, valves, pressure switch, active faults and the cleaning step. When the
display can't be reached the row says OFFLINE with the reason, so gaps are
visible. "uptime_s" going back to a small number means the display restarted.
"""
import argparse
import csv
import json
import os
import signal
import sys
import time
import urllib.request

COLUMNS = ["time", "link", "age_ms", "link_errors", "rssi", "uptime_s", "wifi_drops",
           "state", "cmd", "heater", "temp_f", "tds1_ppm", "tds2_ppm",
           "boiler_g", "collector_g", "reservoir_g",
           "main", "refill", "transfer", "pressure_sw",
           "faults", "tds2_alert", "clean_step", "clean_phase", "clean_left_s", "error"]


def row_from(d):
    """One CSV row (dict) from a /status reply."""
    s = d.get("status") or {}
    v = s.get("valves") or {}
    c = s.get("clean") or {}
    faults = sorted(k for k, on in (s.get("fault") or {}).items() if on)
    return {
        "link": int(bool(d.get("link"))), "age_ms": d.get("age_ms"),
        "link_errors": d.get("errors"), "rssi": d.get("rssi"),
        "uptime_s": d.get("uptime_s"), "wifi_drops": d.get("wifi_drops"),
        "state": s.get("state"), "cmd": s.get("cmd"), "heater": s.get("heater"),
        "temp_f": s.get("temp_f"), "tds1_ppm": s.get("tds1_ppm"), "tds2_ppm": s.get("tds2_ppm"),
        "boiler_g": s.get("boiler_g"), "collector_g": s.get("collector_g"),
        "reservoir_g": s.get("reservoir_g"),
        "main": v.get("main"), "refill": v.get("refill"), "transfer": v.get("transfer"),
        "pressure_sw": s.get("pressure_sw"),
        "faults": ";".join(faults),
        "tds2_alert": int(bool((s.get("alert") or {}).get("tds2"))),
        "clean_step": c.get("step"), "clean_phase": c.get("phase"),
        "clean_left_s": c.get("left_s"),
        "error": s.get("error"),        # the Pico's fail-safe status carries one
    }


def fetch(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://192.168.50.140/status")
    ap.add_argument("--dir", default="~/wqcs_logs")
    ap.add_argument("--every", type=float, default=5.0, help="seconds between polls")
    args = ap.parse_args()
    out_dir = os.path.expanduser(args.dir)
    os.makedirs(out_dir, exist_ok=True)

    stop = []
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    day, f, w = None, None, None
    print("logging %s every %g s to %s" % (args.url, args.every, out_dir), flush=True)
    try:
        while not stop:
            t0 = time.time()
            today = time.strftime("%Y-%m-%d")
            if today != day:                      # new file each day
                if f:
                    f.close()
                path = os.path.join(out_dir, "wqcs_%s.csv" % today)
                new = not os.path.exists(path)
                f = open(path, "a", newline="")
                w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
                if new:
                    w.writeheader()
                day = today
            try:
                row = row_from(fetch(args.url, timeout=min(4.0, args.every)))
            except Exception as e:                # unreachable, timeout, bad JSON
                row = {"state": "OFFLINE", "error": "%s: %s" % (type(e).__name__, e)}
            row["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
            w.writerow(row)
            f.flush()
            time.sleep(max(0.0, args.every - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        if f:
            f.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
