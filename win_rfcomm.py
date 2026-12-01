"""Small Windows RFCOMM transport; Python standard library only.

This module sends no application data on its own and has no command-line writer.
The caller supplies the service UUID and owns the read-only request protocol.
Use ``with connect(mac, uuid) as link: ...``. This is a single-threaded transport.

ABI references (Microsoft's SDK headers, inspected during implementation):
https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/um/ws2bth.h
https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/um/WinSock2.h
ws2bth.h includes pshpack1.h: SOCKADDR_BTH is 30 bytes, not naturally aligned.

Secure RFCOMM options and connection diagnostics follow:
https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-socket-options
https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-getpeername
https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-send
Security is requested before connecting, matching Android's secure RFCOMM API.
Successful send counts mean Winsock accepted bytes, not confirmed remote delivery.
"""

import ctypes as C
import math
import os
import re
import time
from uuid import UUID

AF_BTH = 32
SOCK_STREAM = 1
BTHPROTO_RFCOMM = 3
SOCKET = C.c_size_t                 # SDK: UINT_PTR, including on 32-bit Windows.
INVALID_SOCKET = SOCKET(-1).value
SOCKET_ERROR = -1
FIONBIO = 0x8004667E
SOL_SOCKET = 0xFFFF
SO_ERROR = 0x1007
SOL_RFCOMM = BTHPROTO_RFCOMM
SO_BTH_AUTHENTICATE = 0x80000001
SO_BTH_ENCRYPT = 0x00000002
WSAEWOULDBLOCK = 10035
WSAEINTR = 10004


class _GUID(C.Structure):
    _fields_ = [("Data1", C.c_uint32), ("Data2", C.c_uint16),
                ("Data3", C.c_uint16), ("Data4", C.c_ubyte * 8)]


class _SOCKADDR_BTH(C.Structure):
    _pack_ = 1
    _fields_ = [("addressFamily", C.c_uint16), ("btAddr", C.c_uint64),
                ("serviceClassId", _GUID), ("port", C.c_uint32)]


class _FD_SET(C.Structure):
    _fields_ = [("fd_count", C.c_uint32), ("fd_array", SOCKET * 64)]


class _TIMEVAL(C.Structure):
    # Windows long remains 32 bits on Win64; c_long is 64 bits on Linux.
    _fields_ = [("tv_sec", C.c_int32), ("tv_usec", C.c_int32)]


class _WSADATA(C.Structure):
    _fields_ = [("wVersion", C.c_uint16), ("wHighVersion", C.c_uint16)]
    if C.sizeof(C.c_void_p) == 8:
        _fields_ += [("iMaxSockets", C.c_uint16), ("iMaxUdpDg", C.c_uint16),
                     ("lpVendorInfo", C.c_void_p), ("szDescription", C.c_char * 257),
                     ("szSystemStatus", C.c_char * 129)]
    else:
        _fields_ += [("szDescription", C.c_char * 257),
                     ("szSystemStatus", C.c_char * 129), ("iMaxSockets", C.c_uint16),
                     ("iMaxUdpDg", C.c_uint16), ("lpVendorInfo", C.c_void_p)]


_ERRORS = {
    10004: "WSAEINTR: operation interrupted",
    10013: "WSAEACCES: access/authentication failed; check Windows pairing",
    10022: "WSAEINVAL: unsupported or invalid socket operation",
    10038: "WSAENOTSOCK: socket is no longer valid",
    10047: "WSAEAFNOSUPPORT: this Windows Bluetooth stack does not expose AF_BTH",
    10049: "WSAEADDRNOTAVAIL: device/service address is unavailable",
    10050: "WSAENETDOWN: Bluetooth/network subsystem is unavailable",
    10051: "WSAENETUNREACH: Bluetooth radio/link cannot reach the device",
    10053: "WSAECONNABORTED: connection aborted locally",
    10054: "WSAECONNRESET: device reset the connection",
    10055: "WSAENOBUFS: insufficient socket resources",
    10057: "WSAENOTCONN: socket is not connected",
    10060: "WSAETIMEDOUT: Bluetooth connection timed out",
    10061: "WSAECONNREFUSED: device refused this service connection",
    10064: "WSAEHOSTDOWN: device is unavailable",
    10065: "WSAEHOSTUNREACH: device cannot be reached",
    10101: "WSAEDISCON: device disconnected the RFCOMM channel",
    10108: "WSASERVICE_NOT_FOUND: requested Bluetooth service was not found",
    10109: "WSATYPE_NOT_FOUND: Bluetooth service UUID was not found",
}


class BluetoothError(OSError):
    """Winsock failure, with its numeric code in errno and winerror."""

    def __init__(self, operation, code):
        detail = _ERRORS.get(code)
        if detail is None:
            formatter = getattr(C, "FormatError", None)
            detail = formatter(code).strip() if formatter else "Winsock error"
        super().__init__(code, "%s: %s (WSA %s)" % (operation, detail, code))
        self.winerror = code
        self.operation = operation


def _timeout(value):
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("timeout must be a finite number greater than zero")
    return value


def _address(mac, service_uuid):
    if not isinstance(mac, str) or not re.fullmatch(
        r"(?:[0-9a-fA-F]{12}|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|"
        r"(?:[0-9a-fA-F]{2}-){5}[0-9a-fA-F]{2})", mac
    ):
        raise ValueError("MAC must contain six hex octets, e.g. 02:00:00:00:00:01")
    guid = service_uuid if isinstance(service_uuid, UUID) else UUID(str(service_uuid))
    addr = _SOCKADDR_BTH()
    addr.addressFamily = AF_BTH
    addr.btAddr = int(mac.replace(":", "").replace("-", ""), 16)
    addr.serviceClassId = _GUID.from_buffer_copy(guid.bytes_le)
    addr.port = 0                  # Windows resolves the supplied UUID using SDP.
    return addr


def _load_winsock():
    if os.name != "nt":
        raise OSError("Native RFCOMM transport requires Windows with Bluetooth enabled")
    api = C.WinDLL("Ws2_32.dll")
    signatures = {
        "WSAStartup": (C.c_int, [C.c_uint16, C.POINTER(_WSADATA)]),
        "WSACleanup": (C.c_int, []),
        "WSAGetLastError": (C.c_int, []),
        "socket": (SOCKET, [C.c_int, C.c_int, C.c_int]),
        "ioctlsocket": (C.c_int, [SOCKET, C.c_int32, C.POINTER(C.c_uint32)]),
        "connect": (C.c_int, [SOCKET, C.c_void_p, C.c_int]),
        "select": (C.c_int, [C.c_int, C.POINTER(_FD_SET), C.POINTER(_FD_SET),
                             C.POINTER(_FD_SET), C.POINTER(_TIMEVAL)]),
        "getsockopt": (C.c_int, [SOCKET, C.c_int, C.c_int, C.c_void_p,
                                 C.POINTER(C.c_int)]),
        "setsockopt": (C.c_int, [SOCKET, C.c_int, C.c_int, C.c_void_p, C.c_int]),
        "getpeername": (C.c_int, [SOCKET, C.c_void_p, C.POINTER(C.c_int)]),
        "send": (C.c_int, [SOCKET, C.c_void_p, C.c_int, C.c_int]),
        "recv": (C.c_int, [SOCKET, C.c_void_p, C.c_int, C.c_int]),
        "closesocket": (C.c_int, [SOCKET]),
    }
    for name, (result, args) in signatures.items():
        function = getattr(api, name)
        function.restype = result
        function.argtypes = args
    return api


class RFCOMMConnection:
    """A connected stream; use connect() to construct it.

    sendall uses one deadline for the entire byte string. recv returns available
    bytes (possibly fewer than requested), b'' on peer EOF, or raises TimeoutError.
    None as a method timeout uses the default established by connect().
    """

    def __init__(self, api, timeout, secure=True):
        self._api = api
        self._socket = INVALID_SOCKET
        self._started = False
        self.timeout = timeout
        self._secure_requested = secure
        self._bytes_sent = 0
        self._bytes_received = 0
        self._peer_address = None
        self._peer_channel = None
        self._peer_info_error = None

    @property
    def protocol(self):
        return "RFCOMM"

    @property
    def secure_requested(self):
        """Whether both authentication and encryption were requested at connect."""
        return self._secure_requested

    @property
    def bytes_sent(self):
        """Cumulative bytes accepted by Winsock, not a remote acknowledgement."""
        return self._bytes_sent

    @property
    def bytes_received(self):
        return self._bytes_received

    @property
    def peer_address(self):
        """Address returned by getpeername, or None if unavailable."""
        return self._peer_address

    @property
    def peer_channel(self):
        """Actual RFCOMM channel returned by getpeername, or None if unavailable."""
        return self._peer_channel

    @property
    def peer_info_error(self):
        """Non-fatal peer-query diagnostic, or None on success."""
        return self._peer_info_error

    def _read_peer(self):
        address = _SOCKADDR_BTH()
        size = C.c_int(C.sizeof(address))
        try:
            result = self._api.getpeername(self._socket, C.byref(address), C.byref(size))
        except (AttributeError, OSError) as exc:
            self._peer_info_error = "getpeername unavailable: %s" % exc
            return
        if result == SOCKET_ERROR:
            self._peer_info_error = str(BluetoothError("getpeername", self._api.WSAGetLastError()))
            return
        if size.value < C.sizeof(address) or address.addressFamily != AF_BTH:
            self._peer_info_error = "getpeername returned an unexpected Bluetooth address format"
            return
        raw = "%012X" % address.btAddr
        self._peer_address = ":".join(raw[i:i + 2] for i in range(0, 12, 2))
        if 1 <= address.port <= 30:
            self._peer_channel = address.port
        else:
            self._peer_info_error = "getpeername did not report a valid RFCOMM channel (port=%s)" % address.port

    def _check_open(self):
        if self._socket == INVALID_SOCKET:
            raise ValueError("RFCOMM connection is closed")

    def _deadline(self, timeout):
        self._check_open()
        return time.monotonic() + _timeout(self.timeout if timeout is None else timeout)

    def _wait(self, deadline, operation, reading=False):
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("RFCOMM %s exceeded its time limit" % operation)
            ready = _FD_SET()
            ready.fd_count, ready.fd_array[0] = 1, self._socket
            errors = _FD_SET()
            errors.fd_count, errors.fd_array[0] = 1, self._socket
            # Short waits also let Python process Ctrl+C promptly.
            micros = max(1, math.ceil(min(remaining, 0.25) * 1_000_000))
            interval = _TIMEVAL(micros // 1_000_000, micros % 1_000_000)
            count = self._api.select(0, C.byref(ready) if reading else None,
                                     None if reading else C.byref(ready),
                                     C.byref(errors), C.byref(interval))
            if count == SOCKET_ERROR:
                error = self._api.WSAGetLastError()
                if error == WSAEINTR:
                    continue
                raise BluetoothError(operation + "/select", error)
            if count:
                # Required for nonblocking connect: writability alone is not success.
                error = C.c_int()
                length = C.c_int(C.sizeof(error))
                if self._api.getsockopt(self._socket, SOL_SOCKET, SO_ERROR,
                                        C.byref(error), C.byref(length)) == SOCKET_ERROR:
                    raise BluetoothError(operation + "/SO_ERROR", self._api.WSAGetLastError())
                if error.value:
                    raise BluetoothError(operation, error.value)
                if ready.fd_count:
                    return
                # An exception event with no error is not proof of readiness.
                raise BluetoothError(operation + "/exception event", 10053)

    def sendall(self, data, timeout=None):
        """Send the complete byte string, including partial-send handling."""
        deadline = self._deadline(timeout)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes, bytearray, or memoryview")
        data = bytes(data)
        if not data:
            return
        buffer = C.create_string_buffer(data)
        offset = 0
        while offset < len(data):
            self._wait(deadline, "send")
            count = self._api.send(self._socket, C.byref(buffer, offset),
                                   min(len(data) - offset, 0x7FFFFFFF), 0)
            if count == SOCKET_ERROR:
                error = self._api.WSAGetLastError()
                if error in (WSAEWOULDBLOCK, WSAEINTR):
                    continue
                raise BluetoothError("send", error)
            if count == 0:
                raise ConnectionError("RFCOMM peer stopped accepting data")
            offset += count
            self._bytes_sent += count

    def recv(self, max_bytes, timeout=None):
        """Read up to max_bytes; a short result is valid and EOF returns b''."""
        deadline = self._deadline(timeout)
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or not 1 <= max_bytes <= 0x7FFFFFFF:
            raise ValueError("max_bytes must be an integer from 1 through 2147483647")
        buffer = C.create_string_buffer(max_bytes)
        while True:
            self._wait(deadline, "receive", reading=True)
            count = self._api.recv(self._socket, buffer, max_bytes, 0)
            if count != SOCKET_ERROR:
                self._bytes_received += count
                return buffer.raw[:count]
            error = self._api.WSAGetLastError()
            if error not in (WSAEWOULDBLOCK, WSAEINTR):
                raise BluetoothError("receive", error)

    def close(self):
        """Release the socket and its matching Winsock reference; idempotent."""
        sock, self._socket = self._socket, INVALID_SOCKET
        try:
            if sock != INVALID_SOCKET:
                # Default linger is disabled; closesocket does not wait for delivery.
                self._api.closesocket(sock)
        finally:
            if self._started:
                self._started = False
                self._api.WSACleanup()

    def __enter__(self):
        self._check_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def connect(mac, uuid, timeout=15.0, secure=True):
    """Connect to a Bluetooth RFCOMM service, returning a context manager.

    Sends no application commands and does not remove devices or change settings.
    With secure=True, Windows must establish authentication and encryption; an OS
    pairing prompt can appear if needed. No automatic insecure fallback is used.
    """
    return _connect_address(_address(mac, uuid), timeout, secure)


def _channel_address(mac, channel):
    if not isinstance(channel, int) or isinstance(channel, bool) or not 1 <= channel <= 30:
        raise ValueError("RFCOMM channel must be an integer from 1 through 30")
    address = _address(mac, UUID(int=0))
    address.port = channel
    return address


def connect_channel(mac, channel, timeout=15.0, secure=True):
    """Connect to an explicit RFCOMM channel obtained from this device's SDP.

    The caller must discover the channel first. The transport does not scan or
    guess channel numbers. The service GUID is zero; the explicit port selects
    the remote endpoint, as documented by Microsoft for Bluetooth/connect.
    """
    return _connect_address(_channel_address(mac, channel), timeout, secure)


def _connect_address(address, timeout, secure):
    if not isinstance(secure, bool):
        raise TypeError("secure must be True or False")
    duration = _timeout(timeout)
    link = RFCOMMConnection(_load_winsock(), duration, secure)
    try:
        data = _WSADATA()
        result = link._api.WSAStartup(0x0202, C.byref(data))
        if result:
            raise BluetoothError("WSAStartup", result)  # Returns its own error code.
        link._started = True
        if data.wVersion != 0x0202:
            raise OSError("This Windows stack did not provide Winsock 2.2")
        link._socket = link._api.socket(AF_BTH, SOCK_STREAM, BTHPROTO_RFCOMM)
        if link._socket == INVALID_SOCKET:
            raise BluetoothError("socket", link._api.WSAGetLastError())
        if secure:
            required = C.c_uint32(1)  # SDK ULONG is 4 bytes, also on Win64.
            for name, option in (("SO_BTH_AUTHENTICATE", SO_BTH_AUTHENTICATE),
                                 ("SO_BTH_ENCRYPT", SO_BTH_ENCRYPT)):
                # optname is a signed Windows int; preserve the high-bit flag.
                if link._api.setsockopt(link._socket, SOL_RFCOMM, C.c_int32(option).value,
                                       C.byref(required), C.sizeof(required)) == SOCKET_ERROR:
                    raise BluetoothError("secure connect/" + name, link._api.WSAGetLastError())
        enabled = C.c_uint32(1)
        if link._api.ioctlsocket(link._socket, FIONBIO, C.byref(enabled)) == SOCKET_ERROR:
            raise BluetoothError("nonblocking mode", link._api.WSAGetLastError())
        deadline = time.monotonic() + duration
        if link._api.connect(link._socket, C.byref(address), C.sizeof(address)) == SOCKET_ERROR:
            error = link._api.WSAGetLastError()
            if error not in (WSAEWOULDBLOCK, 10036, 10037):
                raise BluetoothError("connect", error)
            link._wait(deadline, "connect")
        link._read_peer()
        return link
    except BaseException:
        link.close()
        raise
