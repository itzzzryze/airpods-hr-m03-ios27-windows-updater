"""Loopback stream adapter between the original JVM SDK and Windows RFCOMM.

One worker owns all native Bluetooth I/O; no concurrent Winsock send/recv calls.
Frames are forwarded without synthesizing device responses or acknowledgements.
The caller must validate identity/files and obtain the user's flash instruction
before starting this bridge. This module has no standalone command-line writer.
"""

import hmac
import queue
import secrets
import socket
import struct
import threading
import time

from win_rfcomm import connect, connect_channel

VENDOR_UUID = "00000000-0000-0000-0099-aabbccddeeff"
MAX_FRAME = 2000


def validate_frame(frame, outgoing=False):
    if not 6 <= len(frame) <= MAX_FRAME:
        raise ValueError("Invalid SDK/RACE frame length")
    if frame[0] not in (0x05, 0x07, 0x15):
        raise ValueError("Unexpected RACE channel")
    allowed_types = (0x5A, 0x5C) if outgoing else (0x5A, 0x5B, 0x5C, 0x5D)
    if frame[1] not in allowed_types or int.from_bytes(frame[2:4], "little") + 4 != len(frame):
        raise ValueError("Invalid SDK/RACE frame header")
    return frame


class RaceFramer:
    def __init__(self):
        self.pending = bytearray()
        self.discarded = 0

    def feed(self, chunk):
        self.pending.extend(chunk)
        frames = []
        while len(self.pending) >= 4:
            length = int.from_bytes(self.pending[2:4], "little") + 4
            if self.pending[0] not in (5, 7, 0x15) or self.pending[1] not in (0x5A, 0x5B, 0x5C, 0x5D) or not 6 <= length <= MAX_FRAME:
                del self.pending[0]
                self.discarded += 1
                if self.discarded > 32768:
                    raise ValueError("Excessive non-RACE data on update service")
                continue
            if len(self.pending) < length:
                break
            frames.append(validate_frame(bytes(self.pending[:length])))
            del self.pending[:length]
        return frames


def recv_exact(sock, length):
    result = bytearray()
    while len(result) < length:
        part = sock.recv(length - len(result))
        if not part:
            raise EOFError("JVM connection closed")
        result.extend(part)
    return bytes(result)


class NativeBridge:
    def __init__(self, mac, *, connector=connect, initial_channel=None,
                 channel_connector=connect_channel, event=lambda kind, detail: None):
        if initial_channel is not None and (not isinstance(initial_channel, int) or
                isinstance(initial_channel, bool) or not 1 <= initial_channel <= 30):
            raise ValueError("Invalid previously discovered update channel")
        self.mac = mac
        self.connector = connector
        self.initial_channel = initial_channel
        self.channel_connector = channel_connector
        self.event = event
        self.token = secrets.token_hex(16)
        self.stopped = threading.Event()
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(2)
        self.server.settimeout(0.5)
        self.port = self.server.getsockname()[1]
        self.thread = None
        self.tx_bytes = 0
        self.rx_bytes = 0
        self.session_count = 0
        self.errors = []

    def start(self):
        self.thread = threading.Thread(target=self._serve, name="hr-native-bridge", daemon=True)
        self.thread.start()

    def close(self):
        self.stopped.set()
        self.server.close()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=9)

    def _serve(self):
        while not self.stopped.is_set():
            try:
                peer, address = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with peer:
                peer.settimeout(5)
                try:
                    # The exact token is never logged. Only the child JVM receives it.
                    supplied = recv_exact(peer, 33)
                    if not hmac.compare_digest(supplied, self.token.encode("ascii") + b"\n"):
                        raise ValueError("Loopback session token mismatch")
                    self._session(peer)
                except (OSError, EOFError, ValueError) as exc:
                    if not self.stopped.is_set():
                        message = type(exc).__name__ + ": " + str(exc)
                        self.errors.append(message)
                        self.event("bridge_session_ended", message)

    def _session(self, peer):
        self.event("connecting", self.mac)
        first = self.session_count == 0 and self.initial_channel is not None
        connection = (self.channel_connector(self.mac, self.initial_channel, timeout=8.0, secure=True)
                      if first else self.connector(self.mac, VENDOR_UUID, timeout=8.0, secure=True))
        with connection as radio:
            if radio.peer_address and radio.peer_address != self.mac:
                raise ValueError("RFCOMM target address changed")
            if first and radio.peer_channel is not None and radio.peer_channel != self.initial_channel:
                raise ValueError("RFCOMM update channel differs from the checked endpoint")
            self.session_count += 1
            self.event("connected", str(self.session_count))
            peer.sendall(struct.pack(">I", 0))
            peer.settimeout(0.5)
            pending = queue.Queue(maxsize=32)
            ended = threading.Event()
            reader_errors = []

            def read_jvm():
                # TCP is a stream: retain incomplete headers/bodies across timeouts.
                buffer = bytearray()
                try:
                    while not ended.is_set() and not self.stopped.is_set():
                        try:
                            chunk = peer.recv(8192)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buffer.extend(chunk)
                        while len(buffer) >= 4:
                            length = struct.unpack_from(">I", buffer)[0]
                            if not 6 <= length <= MAX_FRAME:
                                raise ValueError("Invalid loopback frame size")
                            if len(buffer) < length + 4:
                                break
                            frame = validate_frame(bytes(buffer[4:4 + length]), outgoing=True)
                            del buffer[:4 + length]
                            pending.put(frame, timeout=3)
                except (OSError, ValueError, queue.Full) as exc:
                    reader_errors.append(str(exc))
                finally:
                    ended.set()

            reader = threading.Thread(target=read_jvm, name="hr-jvm-reader", daemon=True)
            reader.start()
            framer = RaceFramer()
            try:
                while not self.stopped.is_set():
                    # A lost JVM may represent abort/failure: do not send queued
                    # flash writes after the SDK is no longer waiting for replies.
                    if ended.is_set():
                        if reader_errors:
                            raise ValueError(reader_errors[0])
                        break
                    for _ in range(32):
                        if ended.is_set() or self.stopped.is_set():
                            break
                        try:
                            frame = pending.get_nowait()
                        except queue.Empty:
                            break
                        before = getattr(radio, "bytes_sent", None)
                        complete_send = False
                        try:
                            radio.sendall(frame, timeout=3)
                            complete_send = True
                        finally:
                            after = getattr(radio, "bytes_sent", None)
                            if isinstance(before, int) and isinstance(after, int):
                                self.tx_bytes += max(0, after - before)
                            elif complete_send:
                                self.tx_bytes += len(frame)
                    if ended.is_set():
                        if reader_errors:
                            raise ValueError(reader_errors[0])
                        break
                    try:
                        chunk = radio.recv(4096, timeout=0.02)
                    except TimeoutError:
                        continue
                    if not chunk:
                        self.event("radio_closed", "Device ended RFCOMM")
                        break
                    self.rx_bytes += len(chunk)
                    for frame in framer.feed(chunk):
                        peer.sendall(struct.pack(">I", len(frame)) + frame)
            finally:
                ended.set()
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                reader.join(timeout=1)
