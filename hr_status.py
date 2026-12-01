"""Read the HR app's AT+CB status response; retain version fields only.

The inspected HR+ Android installer sends the String ``AT+CB`` with CRLF on
standard SPP, then repeats after three seconds. No other command is used here.
Names, serial numbers and other field values are neither returned nor printed.
"""

import re
import time

REQUEST = b"AT+CB\r\n"
FULL_PROFILE = re.compile(r"A5G_[A-Z0-9_]{3,110}_[0-9]{3}_[0-9]{8}_[LR]\Z")
VERSION_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+/-]{0,159}\Z")


class StatusParser:
    def __init__(self):
        self.pending = bytearray()
        self.discarding = False
        self.bytes_received = 0
        self.complete_lines = 0
        self.oversized_lines = 0
        self.nontext_bytes = 0
        self.fields = set()
        self.versions = []

    @property
    def profiles(self):
        return [v for v in self.versions if FULL_PROFILE.fullmatch(v)]

    def feed(self, chunk):
        self.bytes_received += len(chunk)
        for value in chunk:
            if value in (10, 13):
                if self.pending and not self.discarding:
                    self._line(bytes(self.pending))
                self.pending.clear()
                self.discarding = False
            elif not self.discarding:
                if value != 9 and not 32 <= value <= 126:
                    self.nontext_bytes += 1
                self.pending.append(value)
                if len(self.pending) > 512:
                    self.oversized_lines += 1
                    self.pending.clear()
                    self.discarding = True

    def _line(self, raw):
        self.complete_lines += 1
        try:
            line = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            return
        match = re.fullmatch(r"\+?([A-Za-z][A-Za-z0-9_]{0,31})\s*=\s*(.*)", line)
        if not match:
            return
        key, value = match.groups()
        key = key.upper()
        if len(self.fields) < 64:
            self.fields.add(key)
        if key == "VER" and VERSION_VALUE.fullmatch(value) and value not in self.versions:
            if len(self.versions) < 8:
                self.versions.append(value)

    def summary(self):
        return {
            "bytes_received": self.bytes_received,
            "complete_lines": self.complete_lines,
            "field_names": sorted(self.fields),
            "versions": list(self.versions),
            "full_profiles": self.profiles,
            "unfinished_line_bytes": len(self.pending),
            "oversized_lines": self.oversized_lines,
            "nontext_bytes": self.nontext_bytes,
        }


def query_status(link, *, seconds=9.0, log=lambda message: None, clock=time.monotonic):
    """Use exactly AT+CB+CRLF, at most twice, on an already connected endpoint."""
    parser = StatusParser()
    started = clock()
    deadline = started + seconds
    retry_at = started + 3.0
    sent_count = 0
    tx_before = getattr(link, "bytes_sent", None)
    settle_deadline = None
    result = {"end": "time_limit", "tx_accepted": 0}

    def send():
        nonlocal sent_count
        link.sendall(REQUEST, timeout=min(2.0, max(0.001, deadline - clock())))
        sent_count += 1
        result["tx_accepted"] += len(REQUEST)
        log("AT+CB + CRLF sent (%d/2); accepted by Windows" % sent_count)

    try:
        send()
        while clock() < deadline:
            if parser.profiles and settle_deadline is None:
                settle_deadline = min(deadline, clock() + 0.5)
            if settle_deadline is not None and clock() >= settle_deadline:
                break
            if parser.bytes_received >= 16 * 1024:
                result["end"] = "response_limit"
                break
            if sent_count == 1 and not parser.profiles and clock() >= retry_at:
                send()
            remaining = (settle_deadline if settle_deadline is not None else deadline) - clock()
            if remaining <= 0:
                break
            if sent_count == 1 and not parser.profiles:
                remaining = min(remaining, retry_at - clock())
            try:
                chunk = link.recv(1024, timeout=max(0.001, remaining))
            except TimeoutError:
                continue
            if not chunk:
                result["end"] = "peer_closed"
                break
            parser.feed(chunk)
    except (OSError, ValueError) as exc:
        result["end"] = "io_error"
        result["error"] = str(exc)
    result.update(parser.summary())
    if parser.profiles:
        result["end"] = "full_profile_received"
    tx_after = getattr(link, "bytes_sent", None)
    if isinstance(tx_before, int) and isinstance(tx_after, int):
        result["tx_accepted"] = tx_after - tx_before
    result["seconds"] = round(clock() - started, 3)
    result["requests_sent"] = sent_count
    return result
