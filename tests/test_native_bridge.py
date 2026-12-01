"""Real loopback protocol tests with a simulated, explicitly non-device radio.

No Bluetooth radio, SDK engine, or firmware writes are used by these tests.
"""

import queue
import socket
import struct
import threading
import time
import unittest

from native_bridge import NativeBridge, VENDOR_UUID, recv_exact


MAC = "02:00:00:00:00:01"
REQUEST = bytes.fromhex("05 5A 02 00 01 03")
REPLY = bytes.fromhex("05 5B 03 00 01 03 00")
NOTICE = bytes.fromhex("05 5D 03 00 07 1C 00")


def wait_until(predicate, timeout=2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


class SimulatedRadio:
    def __init__(self, *, peer=MAC, block_receive=False):
        self.peer_address = peer
        self.peer_channel = None
        self.incoming = queue.Queue()
        self.sent = []
        self.bytes_sent = 0
        self.io_threads = set()
        self.closed = threading.Event()
        self.receiving = threading.Event()
        self.release_receive = threading.Event()
        if not block_receive:
            self.release_receive.set()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed.set()

    def sendall(self, value, timeout=None):
        self.io_threads.add(threading.get_ident())
        self.sent.append(bytes(value))
        self.bytes_sent += len(value)

    def recv(self, size, timeout=None):
        self.io_threads.add(threading.get_ident())
        self.receiving.set()
        if not self.release_receive.wait(3):
            raise TimeoutError("Test receive gate not released")
        try:
            chunk = self.incoming.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("Simulated receive idle") from None
        if isinstance(chunk, Exception):
            raise chunk
        return chunk


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.radios = []
        self.calls = []
        self.events = []

        def connector(mac, uuid, **options):
            self.calls.append((mac, uuid, options))
            return self.radios[len(self.calls) - 1]

        self.bridge = NativeBridge(MAC, connector=connector,
                                   event=lambda kind, detail: self.events.append((kind, detail)))
        self.bridge.start()
        self.clients = []

    def tearDown(self):
        for radio in self.radios:
            radio.release_receive.set()
        for client in self.clients:
            client.close()
        self.bridge.close()
        self.assertFalse(self.bridge.thread.is_alive(), "Bridge worker leaked")

    def connect(self, *, token=None, ready=True):
        client = socket.create_connection(("127.0.0.1", self.bridge.port), timeout=2)
        self.clients.append(client)
        client.sendall((self.bridge.token if token is None else token).encode() + b"\n")
        if ready:
            self.assertEqual(recv_exact(client, 4), b"\0" * 4)
        return client

    def test_bad_nonce_never_opens_radio_or_echoes_token(self):
        client = self.connect(token="f" * 32 if self.bridge.token != "f" * 32 else "e" * 32,
                              ready=False)
        self.assertEqual(client.recv(1), b"")
        self.assertEqual(self.calls, [])
        self.assertTrue(wait_until(lambda: bool(self.bridge.errors)))
        self.assertIn("token mismatch", self.bridge.errors[0])
        self.assertNotIn(self.bridge.token, repr(self.events))

    def test_ready_waits_for_real_connector_and_rejects_other_peer(self):
        radio = SimulatedRadio(peer="02:00:00:00:00:02")
        self.radios.append(radio)
        client = self.connect(ready=False)
        self.assertEqual(client.recv(4), b"")
        self.assertTrue(radio.closed.wait(2))
        self.assertEqual(radio.sent, [])
        self.assertEqual(self.bridge.session_count, 0)
        self.assertEqual(self.calls, [(MAC, VENDOR_UUID, {"timeout": 8.0, "secure": True})])

    def test_split_tcp_prefix_and_body_survive_socket_timeouts(self):
        radio = SimulatedRadio()
        self.radios.append(radio)
        client = self.connect()
        packet = struct.pack(">I", len(REQUEST)) + REQUEST
        client.sendall(packet[:2])
        time.sleep(0.55)  # Deliberately exceeds the bridge's 0.5-second socket timeout.
        client.sendall(packet[2:7])
        time.sleep(0.55)
        self.assertEqual(radio.sent, [])
        client.sendall(packet[7:])
        self.assertTrue(wait_until(lambda: radio.sent == [REQUEST]))
        self.assertEqual(self.bridge.tx_bytes, len(REQUEST))

        # A successful send never manufactures a response from the device.
        client.settimeout(0.06)
        with self.assertRaises(socket.timeout):
            client.recv(1)
        client.settimeout(2)
        radio.incoming.put(REPLY[:3])
        radio.incoming.put(REPLY[3:] + NOTICE)
        expected = struct.pack(">I", len(REPLY)) + REPLY + struct.pack(">I", len(NOTICE)) + NOTICE
        self.assertEqual(recv_exact(client, len(expected)), expected)
        self.assertEqual(self.bridge.rx_bytes, len(REPLY) + len(NOTICE))
        self.assertEqual(len(radio.io_threads), 1)

    def test_sdk_eof_drops_queued_write_before_radio_resumes(self):
        radio = SimulatedRadio(block_receive=True)
        self.radios.append(radio)
        client = self.connect()
        self.assertTrue(radio.receiving.wait(2))
        client.sendall(struct.pack(">I", len(REQUEST)) + REQUEST)
        client.shutdown(socket.SHUT_WR)
        # Wait until the TCP reader has consumed EOF while the sole radio worker
        # is deliberately paused. This makes the queue-draining race reproducible.
        self.assertTrue(wait_until(lambda: not any(t.name == "hr-jvm-reader"
                                                   for t in threading.enumerate())))
        radio.release_receive.set()
        self.assertTrue(radio.closed.wait(2))
        self.assertEqual(radio.sent, [])
        self.assertEqual(self.bridge.tx_bytes, 0)
        self.assertEqual(client.recv(1), b"")

    def test_radio_eof_is_forwarded_and_new_sdk_session_can_reconnect(self):
        first, second = SimulatedRadio(), SimulatedRadio()
        self.radios.extend((first, second))
        client = self.connect()
        first.incoming.put(REPLY)
        first.incoming.put(b"")
        self.assertEqual(recv_exact(client, 4 + len(REPLY)), struct.pack(">I", len(REPLY)) + REPLY)
        self.assertEqual(client.recv(1), b"")
        self.assertTrue(first.closed.wait(2))
        other = self.connect()
        other.sendall(struct.pack(">I", len(REQUEST)) + REQUEST)
        self.assertTrue(wait_until(lambda: second.sent == [REQUEST]))
        self.assertEqual(self.bridge.session_count, 2)

    def test_invalid_outgoing_frame_closes_transport_without_radio_write(self):
        radio = SimulatedRadio()
        self.radios.append(radio)
        client = self.connect()
        # A response is not a valid command generated by the SDK.
        client.sendall(struct.pack(">I", len(REPLY)) + REPLY)
        self.assertEqual(client.recv(1), b"")
        self.assertTrue(radio.closed.wait(2))
        self.assertEqual(radio.sent, [])
        self.assertTrue(wait_until(lambda: bool(self.bridge.errors)))

    def test_partial_radio_send_is_counted_even_when_sendall_fails(self):
        class PartialRadio(SimulatedRadio):
            def sendall(self, value, timeout=None):
                self.bytes_sent += 2
                self.sent.append(bytes(value[:2]))
                raise OSError("Simulated failure after a partial native send")

        radio = PartialRadio()
        self.radios.append(radio)
        client = self.connect()
        client.sendall(struct.pack(">I", len(REQUEST)) + REQUEST)
        self.assertEqual(client.recv(1), b"")
        self.assertTrue(radio.closed.wait(2))
        self.assertEqual(self.bridge.tx_bytes, 2)

    def test_checked_channel_first_then_vendor_uuid_after_reboot(self):
        first, second = SimulatedRadio(), SimulatedRadio()
        first.peer_channel = 3
        self.radios.extend((first, second))
        remaining = iter(self.radios)

        def direct(mac, channel, **options):
            self.calls.append(("channel", mac, channel, options))
            return next(remaining)

        def vendor(mac, uuid, **options):
            self.calls.append(("uuid", mac, uuid, options))
            return next(remaining)

        self.bridge.initial_channel = 3
        self.bridge.channel_connector = direct
        self.bridge.connector = vendor
        client = self.connect()
        first.incoming.put(b"")
        self.assertEqual(client.recv(1), b"")
        self.assertTrue(first.closed.wait(2))
        self.connect()
        self.assertEqual(self.calls, [
            ("channel", MAC, 3, {"timeout": 8.0, "secure": True}),
            ("uuid", MAC, VENDOR_UUID, {"timeout": 8.0, "secure": True}),
        ])

    def test_reported_initial_channel_mismatch_prevents_ready_and_write(self):
        radio = SimulatedRadio()
        radio.peer_channel = 11
        self.radios.append(radio)
        self.bridge.initial_channel = 3
        self.bridge.channel_connector = lambda *args, **kwargs: radio
        client = self.connect(ready=False)
        self.assertEqual(client.recv(4), b"")
        self.assertTrue(radio.closed.wait(2))
        self.assertEqual(radio.sent, [])
        self.assertEqual(self.bridge.session_count, 0)


if __name__ == "__main__":
    unittest.main()
