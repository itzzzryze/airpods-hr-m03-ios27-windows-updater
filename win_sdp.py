"""Read advertised RFCOMM endpoints on one known Bluetooth device (Windows).

This module performs service discovery only. It never opens RFCOMM, scans other
devices, changes pairing, or sends application commands. It returns all matching
records instead of relying on connect(UUID)'s first matching service.

ABI and behavior references:
https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-wsalookupservicebegin-for-service-discovery
https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-wsalookupservicenextw
https://learn.microsoft.com/en-us/windows/win32/bluetooth/bluetooth-and-wsaqueryset-for-service-inquiry
https://github.com/microsoft/win32metadata/blob/main/generation/WinSDK/RecompiledIdlHeaders/um/WinSock2.h

The SDK header defines FLUSHCACHE=0x1000 (some documentation tables transpose
this with FLUSHPREVIOUS). Use only FLUSHCACHE on Begin; RETURN flags go on Next
for the Bluetooth provider. If Begin rejects FLUSHCACHE with WSAEINVAL, retry
without it and record that fallback explicitly. No other error triggers retry.

Native lookup calls may block. The caller must enforce a wall-time limit, e.g.
by invoking this module in a child process. Buffer and record counts are bounded.
All result pointers are validated inside the caller-owned output buffer before
reading; optional metadata problems do not invalidate otherwise valid endpoints.
"""

import ctypes as C
import os
import re
from uuid import UUID

from win_rfcomm import _GUID, _SOCKADDR_BTH, _WSADATA

NS_BTH = 16
AF_BTH = 32
SOCK_STREAM = 1
BTHPROTO_RFCOMM = 3
LUP_FLUSHCACHE = 0x1000
LUP_RETURN_ALL = 0x0FF0
WSAEFAULT = 10014
WSAEINVAL = 10022
NO_MORE = (10102, 10110)
MAX_BUFFER = 256 * 1024
MAX_RECORDS = 64
MAX_ADDRESSES = 64
MAX_CALLS = 128


class _SOCKET_ADDRESS(C.Structure):
    _fields_ = [("lpSockaddr", C.c_void_p), ("iSockaddrLength", C.c_int32)]


class _CSADDR_INFO(C.Structure):
    _fields_ = [("LocalAddr", _SOCKET_ADDRESS), ("RemoteAddr", _SOCKET_ADDRESS),
                ("iSocketType", C.c_int32), ("iProtocol", C.c_int32)]


class _WSAQUERYSETW(C.Structure):
    # Pointer fields are deliberately c_void_p. Using c_wchar_p would dereference
    # untrusted returned pointers automatically before their bounds are checked.
    _fields_ = [("dwSize", C.c_uint32), ("lpszServiceInstanceName", C.c_void_p),
                ("lpServiceClassId", C.c_void_p), ("lpVersion", C.c_void_p),
                ("lpszComment", C.c_void_p), ("dwNameSpace", C.c_uint32),
                ("lpNSProviderId", C.c_void_p), ("lpszContext", C.c_void_p),
                ("dwNumberOfProtocols", C.c_uint32), ("lpafpProtocols", C.c_void_p),
                ("lpszQueryString", C.c_void_p), ("dwNumberOfCsAddrs", C.c_uint32),
                ("lpcsaBuffer", C.c_void_p), ("dwOutputFlags", C.c_uint32),
                ("lpBlob", C.c_void_p)]


def _normalize_mac(mac):
    if not isinstance(mac, str) or not re.fullmatch(
        r"(?:[0-9a-fA-F]{12}|(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}|"
        r"(?:[0-9a-fA-F]{2}-){5}[0-9a-fA-F]{2})", mac
    ):
        raise ValueError("MAC must contain six hex octets")
    compact = mac.replace(":", "").replace("-", "").upper()
    return ":".join(compact[i:i + 2] for i in range(0, 12, 2))


def _load_api():
    if os.name != "nt":
        raise OSError("Native SDP discovery requires Windows")
    api = C.WinDLL("Ws2_32.dll")
    signatures = {
        "WSAStartup": (C.c_int, [C.c_uint16, C.POINTER(_WSADATA)]),
        "WSACleanup": (C.c_int, []),
        "WSAGetLastError": (C.c_int, []),
        "WSALookupServiceBeginW": (C.c_int, [C.POINTER(_WSAQUERYSETW),
                                           C.c_uint32, C.POINTER(C.c_void_p)]),
        "WSALookupServiceNextW": (C.c_int, [C.c_void_p, C.c_uint32,
                                          C.POINTER(C.c_uint32), C.c_void_p]),
        "WSALookupServiceEnd": (C.c_int, [C.c_void_p]),
    }
    for name, (result, args) in signatures.items():
        function = getattr(api, name)
        function.restype = result
        function.argtypes = args
    return api


def _error(stage, message, code=None):
    return {"stage": stage, "code": code, "message": message}


class _ResultBuffer:
    def __init__(self, buffer, length):
        self.start = C.addressof(buffer)
        if length < 0 or length > C.sizeof(buffer):
            raise ValueError("native result length exceeds output buffer")
        self.length = length

    def read(self, pointer, length):
        pointer = int(pointer or 0)
        offset = pointer - self.start
        if length < 0 or offset < 0 or offset > self.length - length:
            raise ValueError("native result pointer is outside output buffer")
        return C.string_at(pointer, length)

    def structure(self, pointer, structure_type):
        return structure_type.from_buffer_copy(self.read(pointer, C.sizeof(structure_type)))

    def utf16_string(self, pointer):
        if not pointer:
            return None
        # Windows WCHAR is 16 bits even when host Python's wchar_t is 32 bits.
        offset = int(pointer) - self.start
        if offset < 0 or offset >= self.length or offset % 2:
            raise ValueError("invalid UTF-16 string pointer")
        available = min(self.length - offset, 2048)
        data = self.read(pointer, available - available % 2)
        for i in range(0, len(data), 2):
            if data[i:i + 2] == b"\x00\x00":
                value = data[:i].decode("utf-16-le", errors="strict")
                # Prevent terminal escape/control characters in a service name.
                return "".join(ch if ch.isprintable() else "?" for ch in value)
        raise ValueError("service name lacks a bounded UTF-16 terminator")


def _parse_record(buffer, length, target_mac):
    result = {"name": None, "service_uuid": None, "addresses": [], "issues": []}
    view = _ResultBuffer(buffer, length)
    query = view.structure(view.start, _WSAQUERYSETW)
    if query.dwSize < C.sizeof(_WSAQUERYSETW) or query.dwSize > length:
        raise ValueError("unexpected WSAQUERYSETW result size")
    result["namespace"] = int(query.dwNameSpace)
    result["output_flags"] = int(query.dwOutputFlags)
    result["native_address_count"] = int(query.dwNumberOfCsAddrs)
    if query.dwNameSpace != NS_BTH:
        result["issues"].append("unexpected namespace; endpoints are rejected")

    try:
        result["name"] = view.utf16_string(query.lpszServiceInstanceName)
    except (ValueError, UnicodeError) as exc:
        result["issues"].append("service name: " + str(exc))
    if query.lpServiceClassId:
        try:
            raw = view.read(query.lpServiceClassId, 16)
            result["service_uuid"] = str(UUID(bytes_le=raw))
        except ValueError as exc:
            result["issues"].append("service UUID: " + str(exc))

    count = int(query.dwNumberOfCsAddrs)
    if count > MAX_ADDRESSES:
        result["issues"].append("address count exceeds limit; endpoints are rejected")
        return result
    if count == 0:
        return result
    # Check the whole address array before iterating it.
    try:
        view.read(query.lpcsaBuffer, count * C.sizeof(_CSADDR_INFO))
    except ValueError as exc:
        result["issues"].append("address array: " + str(exc))
        return result

    for index in range(count):
        pointer = query.lpcsaBuffer + index * C.sizeof(_CSADDR_INFO)
        info = view.structure(pointer, _CSADDR_INFO)
        # Bluetooth-specific documentation puts the remote service in LocalAddr;
        # generic CSADDR semantics and real provider examples use RemoteAddr.
        # Inspect both supplied slots, but accept only this exact target device.
        # A local radio address can never enter the returned channel allowlist.
        for slot in ("RemoteAddr", "LocalAddr"):
            native = getattr(info, slot)
            if not native.lpSockaddr and native.iSockaddrLength == 0:
                continue
            endpoint = {"address": None, "channel": None, "valid": False,
                        "source_slot": slot,
                        "socket_type": int(info.iSocketType), "protocol": int(info.iProtocol),
                        "issues": []}
            result["addresses"].append(endpoint)
            if info.iSocketType != SOCK_STREAM or info.iProtocol != BTHPROTO_RFCOMM:
                endpoint["issues"].append("not an explicit RFCOMM stream endpoint")
            try:
                if native.iSockaddrLength < C.sizeof(_SOCKADDR_BTH):
                    raise ValueError("Bluetooth address is truncated")
                # Check the full advertised length before interpreting the prefix.
                view.read(native.lpSockaddr, native.iSockaddrLength)
                address = view.structure(native.lpSockaddr, _SOCKADDR_BTH)
                if address.addressFamily != AF_BTH:
                    raise ValueError("address family is not Bluetooth")
                if address.btAddr > 0xFFFFFFFFFFFF:
                    raise ValueError("Bluetooth address exceeds 48 bits")
                text = "%012X" % address.btAddr
                actual_mac = ":".join(text[i:i + 2] for i in range(0, 12, 2))
                endpoint["channel"] = int(address.port)
                if actual_mac != target_mac:
                    # Do not persist unrelated/local radio addresses.
                    endpoint["issues"].append("address does not match the requested device")
                else:
                    endpoint["address"] = actual_mac
                if not 1 <= address.port <= 30:
                    endpoint["issues"].append("RFCOMM channel is outside 1..30")
            except ValueError as exc:
                endpoint["issues"].append(str(exc))
            endpoint["valid"] = not endpoint["issues"] and query.dwNameSpace == NS_BTH
    return result


def discover_services(mac, service_uuid, *, _api=None):
    """Return JSON-safe discovery evidence for one UUID on one device.

    ``channels`` contains unique, validated, advertised RFCOMM endpoints only.
    ``complete`` distinguishes an exhausted enumeration from a partial failure.
    ``lookup_flags`` records the actual Begin attempt(s), including fallback.
    ``_api`` is a fake-native test seam and must not be supplied by normal callers.
    """
    mac = _normalize_mac(mac)
    uuid = UUID(str(service_uuid))
    result = {"address": mac, "service_uuid": str(uuid), "records": [],
              "channels": [], "errors": [], "lookup_flags": [], "complete": False}
    try:
        api = _load_api() if _api is None else _api
    except OSError as exc:
        result["errors"].append(_error("load", str(exc)))
        return result

    started = False
    handle = C.c_void_p()
    lookup_open = False
    try:
        startup = api.WSAStartup(0x0202, C.byref(_WSADATA()))
        if startup != 0:
            result["errors"].append(_error("startup", "WSAStartup failed", int(startup)))
            return result
        started = True

        guid = _GUID.from_buffer_copy(uuid.bytes_le)
        # Explicit UTF-16 works for Windows and the Linux mock-native tests.
        context = C.create_string_buffer(("(" + mac + ")\x00").encode("utf-16-le"))
        query = _WSAQUERYSETW()
        query.dwSize = C.sizeof(query)
        query.dwNameSpace = NS_BTH
        query.lpServiceClassId = C.addressof(guid)
        query.lpszContext = C.addressof(context)

        for flags in (LUP_FLUSHCACHE, 0):
            result["lookup_flags"].append({"begin": flags, "next": LUP_RETURN_ALL})
            handle = C.c_void_p()
            status = api.WSALookupServiceBeginW(C.byref(query), flags, C.byref(handle))
            if status == 0:
                lookup_open = True
                break
            code = int(api.WSAGetLastError())
            result["lookup_flags"][-1]["error"] = code
            if flags == LUP_FLUSHCACHE and code == WSAEINVAL:
                continue
            result["errors"].append(_error("begin", "Bluetooth service lookup failed", code))
            return result
        if not lookup_open or not handle.value:
            result["errors"].append(_error("begin", "lookup returned no valid handle"))
            lookup_open = False
            return result

        capacity = 4096
        for _ in range(MAX_CALLS):
            buffer = C.create_string_buffer(capacity)
            _WSAQUERYSETW.from_buffer(buffer).dwSize = C.sizeof(_WSAQUERYSETW)
            size = C.c_uint32(capacity)
            status = api.WSALookupServiceNextW(handle, LUP_RETURN_ALL,
                                             C.byref(size), buffer)
            if status != 0:
                code = int(api.WSAGetLastError())
                if code in NO_MORE:
                    result["complete"] = True
                    break
                if code == WSAEFAULT:
                    if capacity < size.value <= MAX_BUFFER:
                        capacity = int(size.value)
                        continue
                    result["errors"].append(_error("next", "invalid or excessive resize request", code))
                    break
                result["errors"].append(_error("next", "Bluetooth service enumeration failed", code))
                break
            try:
                record = _parse_record(buffer, int(size.value), mac)
                result["records"].append(record)
                for endpoint in record["addresses"]:
                    if endpoint["valid"] and endpoint["channel"] not in result["channels"]:
                        result["channels"].append(endpoint["channel"])
            except ValueError as exc:
                result["records"].append({"name": None, "service_uuid": None,
                                          "addresses": [], "issues": [str(exc)]})
            if len(result["records"]) >= MAX_RECORDS:
                result["errors"].append(_error("next", "service record limit reached"))
                break
        else:
            result["errors"].append(_error("next", "lookup call limit reached"))
    finally:
        if lookup_open:
            if api.WSALookupServiceEnd(handle) != 0:
                code = int(api.WSAGetLastError())
                result["errors"].append(_error("end", "service lookup cleanup failed", code))
        if started:
            if api.WSACleanup() != 0:
                code = int(api.WSAGetLastError())
                result["errors"].append(_error("cleanup", "Winsock cleanup failed", code))
    return result
