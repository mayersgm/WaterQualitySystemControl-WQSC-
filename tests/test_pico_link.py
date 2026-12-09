"""Host-side tests for ESP-S32CI/pico_link.py line parsing (fake UART)."""
import json
import os
import sys
import types
import unittest

# append, not insert(0): ESP-S32CI has its own main.py, which must not shadow
# Pico/main.py for the control tests (tests/fake_pico.py)
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "ESP-S32CI"))


class FakeUART:
    def __init__(self, *a, **k):
        self.rx = b""

    def any(self):
        return len(self.rx)

    def read(self):
        data, self.rx = self.rx, b""
        return data

    def write(self, data):
        pass


_machine = sys.modules.get("machine") or types.SimpleNamespace()
_machine.UART = FakeUART
sys.modules["machine"] = _machine
import pico_link  # noqa: E402

GOOD = {"cmd": "STOP", "state": "STOPPED", "fault": {"tds1": False},
        "valves": {"main": 0}, "alert": {"tds2": False}}


class PicoLinkTest(unittest.TestCase):
    def setUp(self):
        self.link = pico_link.PicoLink()

    def feed(self, *lines):
        self.link.uart.rx = b"".join(l if isinstance(l, bytes) else
                                     json.dumps(l).encode() + b"\n" for l in lines)
        return self.link.poll()

    def test_good_status_accepted(self):
        self.assertEqual(self.feed(GOOD), GOOD)

    def test_spliced_line_with_wrong_types_rejected(self):
        # 2026-12-08: a spliced line parsed as JSON with "fault" as a float
        self.assertIsNone(self.feed(dict(GOOD, fault=0.0)))
        self.assertEqual(self.link.link_errors, 1)
        self.assertEqual(self.link.last_status, {})

    def test_bad_line_keeps_last_good_status(self):
        self.feed(GOOD)
        self.feed(dict(GOOD, valves=[1, 2]))
        self.assertEqual(self.link.last_status, GOOD)

    def test_non_object_json_rejected(self):
        self.assertIsNone(self.feed(b"123\n"))
        self.assertEqual(self.link.link_errors, 1)

    def test_fail_safe_status_without_cmd_or_alert_accepted(self):
        fs = {"state": "FAULT", "heater": 0, "valves": {"main": 0},
              "fault": {"sensor": True}, "error": "OSError()"}
        self.assertEqual(self.feed(fs), fs)

    def test_clean_block_must_be_a_dict(self):
        self.assertIsNotNone(self.feed(dict(GOOD, clean={"step": 1})))
        self.assertIsNone(self.feed(dict(GOOD, clean=3)))

    def test_limits_reply_routed_separately(self):
        self.feed({"limits": {"boiler_full": 600}, "ok": True, "err": None})
        self.assertEqual(self.link.last_limits["limits"]["boiler_full"], 600)


if __name__ == "__main__":
    unittest.main()
