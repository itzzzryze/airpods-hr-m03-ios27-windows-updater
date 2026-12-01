"""Preserve actual HR settings around an independently authorized SDK update.

No printing, files, firmware commands or invented defaults. Snapshot values are
private local data: callers must not include them in shareable diagnostics.
AT commands and 400 ms pacing were checked against BullSuper's EarPhoneWrite,
OtaUpgradePresenter and DevFragmentPresenter. The caller owns write approval.
"""

import math
import re
import time

TARGET_PROFILE = "A5G_BY_G23_M03_ST_012_20250707_L"
RESTORE_FIELDS = ("SNR", "SN", "SNL", "CA", "CM", "CN")
STATUS_FIELDS = ("CA", "CM", "CN", "CC", "VER")
SETTERS = {"SNR": "AT+SNR=", "SN": "AT+SN=", "SNL": "AT+SNL=",
           "CA": "AT+CA=", "CM": "AT+ICON=", "CN": "AT+EQE="}


def _mac(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", value):
        raise ValueError("Invalid Bluetooth address")
    return value.upper()


def _duration(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Timeout must be finite and positive")
    return value


def _valid(key, value):
    if not isinstance(value, str) or not value or any(not c.isprintable() for c in value):
        return None
    if key == "CA":
        return value if len(value.encode("utf-8")) <= 128 else None
    if key in ("SN", "SNL", "SNR"):
        return value if re.fullmatch(r"[A-Za-z0-9]{1,32}", value) else None
    if key in ("CM", "CN"):
        return str(int(value)) if re.fullmatch(r"[0-9]{1,3}", value) and int(value) <= 255 else None
    if key == "CC":
        return ",".join(str(int(v)) for v in value.split(",")) if (
            re.fullmatch(r"[0-9]{1,3},[0-9]{1,3},[0-9]{1,3}", value)
            and all(int(v) <= 255 for v in value.split(","))) else None
    if key == "VER":
        return value if re.fullmatch(r"A5G_[A-Z0-9_]{3,110}_[0-9]{3}_[0-9]{8}_[LR]", value) else None
    return None


class _Collector:
    def __init__(self):
        self.values, self.invalid = {}, {}
        self.pending, self.total = bytearray(), 0

    def feed(self, chunk, expected):
        self.total += len(chunk)
        if self.total > 32768:
            raise ValueError("Response limit exceeded")
        seen = set()
        for byte in chunk:
            if byte in (10, 13):
                raw, self.pending = bytes(self.pending), bytearray()
                if b"=" not in raw:
                    continue
                key, raw_value = raw.split(b"=", 1)
                if key.startswith(b"+"):
                    key = key[1:]
                if key not in tuple(k.encode() for k in expected):
                    continue
                key = key.decode("ascii")
                seen.add(key)
                try:
                    value = _valid(key, raw_value.decode("utf-8", errors="strict"))
                except UnicodeError:
                    value = None
                if value is None:
                    self.invalid[key] = "invalid_value"
                    self.values.pop(key, None)
                elif key not in self.invalid:
                    if key != "CC" and key in self.values and self.values[key] != value:
                        self.invalid[key] = "conflicting_values"
                        self.values.pop(key, None)
                    else:
                        self.values[key] = value
            else:
                self.pending.append(byte)
                if len(self.pending) > 1024:
                    raise ValueError("Response line limit exceeded")
        return seen


def _exchange(link, command, expected, reader, deadline, clock):
    end = min(deadline, clock() + 4.0)
    if end <= clock():
        raise TimeoutError("Settings deadline exceeded")
    link.sendall(command.encode("ascii") + b"\r\n", timeout=min(2.0, end - clock()))
    seen = set()
    while clock() < end:
        try:
            chunk = link.recv(1024, timeout=min(0.4, max(0.001, end - clock())))
        except TimeoutError:
            if set(expected) <= seen:
                return
            continue
        if not chunk:
            raise ConnectionError("Settings channel closed")
        seen.update(reader.feed(chunk, expected))


def _drain(link, deadline, clock):
    """Discard queued echoes/old responses before making fresh read requests."""
    end, count = min(deadline, clock() + 2.0), 0
    while clock() < end and count <= 16384:
        try:
            data = link.recv(1024, timeout=min(0.4, max(0.001, end - clock())))
        except TimeoutError:
            return
        if not data:
            raise ConnectionError("Settings channel closed")
        count += len(data)
    raise ValueError("Could not clear previous responses")


def snapshot_settings(link, mac, *, clock=time.monotonic, sleep=time.sleep, timeout=20.0):
    """Read only eight selected fields; ``complete`` is required before updating.

    ``values`` contains private original values. Missing/invalid/conflicting
    fields never become empty/default values. Charging flag 128 is removed only
    in the separate battery_percent list. Case battery may be unavailable.
    """
    mac, duration = _mac(mac), _duration(timeout)
    if getattr(link, "peer_address", None) not in (None, mac):
        raise ValueError("Connected device does not match the requested address")
    reader, errors = _Collector(), []
    deadline = clock() + duration
    try:
        _drain(link, deadline, clock)
    except (OSError, ValueError) as exc:
        errors.append({"command": "drain", "kind": type(exc).__name__})
    for command, expected in (("AT+CB", STATUS_FIELDS), ("AT+SN", ("SN",)),
                              ("AT+SNL", ("SNL",)), ("AT+SNR", ("SNR",))):
        if errors:
            break
        try:
            _exchange(link, command, expected, reader, deadline, clock)
        except (OSError, ValueError) as exc:
            errors.append({"command": command, "kind": type(exc).__name__})
            break
    required = set(RESTORE_FIELDS + ("VER", "CC"))
    missing = sorted(required - reader.values.keys())
    battery = [None, None, None]
    if "CC" in reader.values:
        for i, raw in enumerate(map(int, reader.values["CC"].split(","))):
            level = raw - 128 if raw >= 128 else raw
            if 0 <= level <= 100:
                battery[i] = level
    return {"schema": 1, "mac": mac, "profile": reader.values.get("VER"),
            "values": reader.values, "missing": missing, "invalid": reader.invalid,
            "errors": errors, "battery_percent": battery,
            "complete": not missing and not errors and all(v is not None for v in battery[:2])}


def restore_settings(link, snapshot, expected_mac, *, profile=TARGET_PROFILE,
                     clock=time.monotonic, sleep=time.sleep, timeout=40.0):
    """Restore captured differences only, then read back; result has no values.

    Caller must authorize this only after a successful SDK update. A missing or
    invalid saved field rejects all writes. An unreadable current field is not
    written. No setter is retried after an uncertain send or failed readback.
    """
    mac, duration = _mac(expected_mac), _duration(timeout)
    result = {"ok": False, "fields": {k: {"status": "not_attempted", "write_attempted": False,
                                          "verified": False} for k in RESTORE_FIELDS}, "errors": []}
    try:
        if (profile != TARGET_PROFILE or snapshot.get("schema") != 1
                or snapshot.get("complete") is not True or _mac(snapshot.get("mac")) != mac):
            raise ValueError("Snapshot or target identity mismatch")
        saved = snapshot.get("values", {})
        if not isinstance(saved, dict) or any(_valid(k, saved.get(k)) is None for k in RESTORE_FIELDS + ("VER",)):
            raise ValueError("Snapshot is missing valid original settings")
        if snapshot.get("profile") != saved["VER"] or not saved["VER"].startswith("A5G_BY_G23_M03_ST_"):
            raise ValueError("Snapshot profile mismatch")
        if any(k in snapshot.get("invalid", {}) for k in RESTORE_FIELDS + ("VER",)):
            raise ValueError("Snapshot contains ambiguous original settings")
    except (AttributeError, TypeError, ValueError, UnicodeError):
        result["errors"].append("invalid_snapshot_or_target")
        return result
    deadline = clock() + duration
    try:
        before = snapshot_settings(link, mac, clock=clock, sleep=sleep, timeout=min(20.0, duration))
        if before["profile"] != profile:
            result["errors"].append("target_profile_not_confirmed")
            return result
        if before["errors"]:
            result["errors"].append("current_settings_read_failed")
            return result
        changed = [k for k in RESTORE_FIELDS if k in before["values"] and before["values"][k] != _valid(k, saved[k])]
        for i, key in enumerate(changed):
            pause = 0.8 if i == 0 else 0.4
            if deadline - clock() <= pause:
                raise TimeoutError("Settings deadline exceeded")
            sleep(pause)
            result["fields"][key]["write_attempted"] = True
            command = (SETTERS[key] + _valid(key, saved[key]) + "\r\n").encode("utf-8")
            link.sendall(command, timeout=min(2.0, deadline - clock()))
        after = before if not changed and before["complete"] else snapshot_settings(
            link, mac, clock=clock, sleep=sleep, timeout=_duration(deadline - clock()))
        for key, outcome in result["fields"].items():
            outcome["verified"] = after["profile"] == profile and after["values"].get(key) == _valid(key, saved[key])
            outcome["status"] = ("restored_verified" if outcome["write_attempted"] else "unchanged_verified") if outcome["verified"] else (
                "readback_mismatch" if key in after["values"] else "readback_unavailable")
        result["ok"] = all(v["verified"] for v in result["fields"].values())
    except (OSError, ValueError) as exc:
        result["errors"].append(type(exc).__name__)
        for outcome in result["fields"].values():
            if outcome["write_attempted"]:
                outcome["status"] = "write_or_readback_unconfirmed"
    return result
