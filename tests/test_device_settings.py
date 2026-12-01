"""Protocol simulations only; no Bluetooth hardware or firmware is touched."""

import copy
import json
import unittest
from collections import deque

import device_settings as settings

MAC = "02:00:00:00:00:01"
OLD = "A5G_BY_G23_M03_ST_008_20250331_L"
VALUES = {"CA": "Example earbuds 🎧", "CM": "2", "CN": "1", "CC": "178,75,255",
          "VER": OLD, "SN": "TEST123456", "SNL": "LEFT12345678", "SNR": "RIGHT1234567"}


class Clock:
    def __init__(self):
        self.now = 0.0
        self.pauses = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds


class Link:
    def __init__(self, clock, values=None):
        self.clock, self.peer_address = clock, MAC
        self.values = copy.deepcopy(VALUES if values is None else values)
        self.queue, self.commands = deque(), []
        self.ignore_writes, self.omit_after_write = set(), set()
        self.wrote = False
        self.bytes_sent = 0

    def emit(self, fields):
        data = b""
        for field in fields:
            if field in self.values and not (self.wrote and field in self.omit_after_write):
                value = self.values[field]
                raw = value if isinstance(value, bytes) else value.encode("utf-8")
                data += field.encode() + b"=" + raw + b"\r\n"
        # Deliberately split Unicode and serial-number bytes across reads.
        self.queue.extend(data[i:i + 3] for i in range(0, len(data), 3))

    def sendall(self, data, timeout=None):
        self.commands.append(data)
        self.bytes_sent += len(data)
        command = data.decode("utf-8")
        assert command.endswith("\r\n")
        command = command[:-2]
        if command == "AT+CB":
            self.emit(settings.STATUS_FIELDS)
        elif command in ("AT+SN", "AT+SNL", "AT+SNR"):
            self.emit((command[3:],))
        else:
            prefix, value = command.split("=", 1)
            key = next(k for k, v in settings.SETTERS.items() if v == prefix + "=")
            self.wrote = True
            if key not in self.ignore_writes:
                self.values[key] = value
            # A setter echo must not qualify as a successful subsequent getter.
            self.queue.append((key + "=" + value + "\r\n").encode("utf-8"))

    def recv(self, maximum, timeout=None):
        if self.queue:
            self.clock.now += 0.001
            return self.queue.popleft()
        self.clock.now += timeout
        raise TimeoutError("mock read timeout")


class SettingsTests(unittest.TestCase):
    def capture(self, values=None):
        clock = Clock()
        link = Link(clock, values)
        snapshot = settings.snapshot_settings(link, MAC, clock=clock, sleep=clock.sleep)
        return snapshot, link, clock

    def restore(self, snapshot, link, clock):
        return settings.restore_settings(link, snapshot, MAC, clock=clock, sleep=clock.sleep)

    def test_fragmented_unicode_name_serials_and_charging_battery(self):
        snapshot, link, _ = self.capture()
        self.assertTrue(snapshot["complete"])
        self.assertEqual(snapshot["values"], VALUES)
        self.assertEqual(snapshot["battery_percent"], [50, 75, None])
        self.assertEqual(link.commands, [b"AT+CB\r\n", b"AT+SN\r\n", b"AT+SNL\r\n", b"AT+SNR\r\n"])

    def test_missing_serial_is_not_replaced_with_a_default(self):
        values = dict(VALUES)
        values.pop("SN")
        snapshot, _, _ = self.capture(values)
        self.assertFalse(snapshot["complete"])
        self.assertIn("SN", snapshot["missing"])
        self.assertNotIn("SN", snapshot["values"])
        clock, link = Clock(), Link(Clock())
        result = self.restore(snapshot, link, clock)
        self.assertFalse(result["ok"])
        self.assertEqual(link.commands, [])

    def test_injected_or_invalid_read_values_are_discarded(self):
        values = dict(VALUES, SN="ABC;AT+ICON=9", CA="name\x00AT+SN=BAD", CM="256")
        snapshot, link, _ = self.capture(values)
        self.assertFalse(snapshot["complete"])
        self.assertEqual(set(snapshot["invalid"]), {"SN", "CA", "CM"})
        self.assertFalse(any(b"=" in command for command in link.commands))

    def test_queued_stale_values_are_discarded_before_fresh_queries(self):
        clock = Clock()
        link = Link(clock)
        link.queue.append(b"SN=STALE\r\nCA=Stale name\r\n")
        snapshot = settings.snapshot_settings(link, MAC, clock=clock, sleep=clock.sleep)
        self.assertEqual(snapshot["values"]["SN"], VALUES["SN"])
        self.assertEqual(snapshot["values"]["CA"], VALUES["CA"])

    def test_restore_writes_only_saved_differences_and_verifies(self):
        snapshot, _, _ = self.capture()
        clock = Clock()
        current = dict(VALUES, VER=settings.TARGET_PROFILE, CA="Default name", CN="0", SNR="DEFAULT123")
        link = Link(clock, current)
        result = self.restore(snapshot, link, clock)
        writes = [c for c in link.commands if b"=" in c]
        self.assertEqual(writes, [b"AT+SNR=RIGHT1234567\r\n",
                                 ("AT+CA=" + VALUES["CA"] + "\r\n").encode(), b"AT+EQE=1\r\n"])
        self.assertEqual(clock.pauses, [0.8, 0.4, 0.4])
        self.assertTrue(result["ok"])
        self.assertTrue(all(v["verified"] for v in result["fields"].values()))
        report = json.dumps(result, ensure_ascii=False)
        for field in ("CA", "SN", "SNL", "SNR"):
            self.assertNotIn(VALUES[field], report)

    def test_unchanged_values_produce_no_setters(self):
        snapshot, _, _ = self.capture()
        clock = Clock()
        link = Link(clock, dict(VALUES, VER=settings.TARGET_PROFILE))
        result = self.restore(snapshot, link, clock)
        self.assertTrue(result["ok"])
        self.assertFalse(any(b"=" in c for c in link.commands))

    def test_mismatched_address_or_profile_prevents_all_writes(self):
        snapshot, _, _ = self.capture()
        for update in ({"mac": "02:00:00:00:00:02"}, {"profile": "unknown"}):
            clock = Clock()
            link = Link(clock)
            result = self.restore(dict(snapshot, **update), link, clock)
            self.assertFalse(result["ok"])
            self.assertEqual(link.commands, [])
        clock = Clock()
        link = Link(clock, dict(VALUES, CA="Changed"))
        self.assertFalse(self.restore(snapshot, link, clock)["ok"])
        self.assertFalse(any(b"=" in c for c in link.commands))

    def test_loaded_snapshot_cannot_inject_commands(self):
        snapshot, _, _ = self.capture()
        snapshot["values"]["SN"] = "GOOD\r\nAT+ICON=255"
        clock = Clock()
        link = Link(clock)
        self.assertFalse(self.restore(snapshot, link, clock)["ok"])
        self.assertEqual(link.commands, [])

    def test_setter_acceptance_without_readback_is_not_success(self):
        snapshot, _, _ = self.capture()
        clock = Clock()
        link = Link(clock, dict(VALUES, VER=settings.TARGET_PROFILE, CM="0"))
        link.ignore_writes.add("CM")
        result = self.restore(snapshot, link, clock)
        self.assertFalse(result["ok"])
        self.assertEqual(result["fields"]["CM"]["status"], "readback_mismatch")

    def test_setter_echo_is_not_counted_as_a_readback(self):
        snapshot, _, _ = self.capture()
        clock = Clock()
        link = Link(clock, dict(VALUES, VER=settings.TARGET_PROFILE, SN="DIFFERENT"))
        link.omit_after_write.add("SN")
        result = self.restore(snapshot, link, clock)
        self.assertFalse(result["ok"])
        self.assertEqual(result["fields"]["SN"]["status"], "readback_unavailable")

    def test_unavailable_current_field_is_not_written(self):
        snapshot, _, _ = self.capture()
        current = dict(VALUES, VER=settings.TARGET_PROFILE)
        current.pop("SN")
        clock = Clock()
        link = Link(clock, current)
        result = self.restore(snapshot, link, clock)
        self.assertFalse(result["ok"])
        self.assertNotIn(b"AT+SN=" + VALUES["SN"].encode() + b"\r\n", link.commands)


if __name__ == "__main__":
    unittest.main()
