"""Select a Windows Bluetooth Classic device explicitly; never auto-flash.

Windows PnP entries are cached device records, not proof of a live connection
or of HR compatibility. The updater separately checks the exact HR profile.
"""
import json
import os
import re
import subprocess

_ADDRESS = re.compile(r"(?:[0-9A-Fa-f]{12}|(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}|(?:[0-9A-Fa-f]{2}-){5}[0-9A-Fa-f]{2})")
_INSTANCE = re.compile(r"BTHENUM\\DEV_([0-9A-F]{12})(?:\\|$)", re.IGNORECASE)


def normalize_address(value):
    if not isinstance(value, str) or not _ADDRESS.fullmatch(value.strip()):
        raise ValueError("Enter a Bluetooth address consisting of six hexadecimal octets.")
    raw = value.strip().replace(":", "").replace("-", "").upper()
    if raw in ("000000000000", "FFFFFFFFFFFF"):
        raise ValueError("Invalid Bluetooth target address.")
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def parse_devices(output):
    """Only accept classic device IDs, not service IDs or LE-only entries."""
    if len(output) > 1024 * 1024:
        raise ValueError("Bluetooth device listing exceeds the size limit")
    rows = json.loads(output.lstrip("\ufeff") or "[]")
    if rows is None:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        raise ValueError("Unexpected Bluetooth device listing")
    devices = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        instance = row.get("InstanceId")
        match = _INSTANCE.match(instance) if isinstance(instance, str) else None
        if not match:
            continue
        try:
            address = normalize_address(match[1])
        except ValueError:
            continue
        name = row.get("FriendlyName")
        name = "".join(c for c in name if c.isprintable())[:100] if isinstance(name, str) else ""
        name = name.strip() or "Unnamed Bluetooth device"
        if address not in devices or devices[address] == "Unnamed Bluetooth device":
            devices[address] = name
    return sorted(devices.items(), key=lambda item: (item[1].casefold(), item[0]))


def list_devices():
    if os.name != "nt":
        raise OSError("Device discovery requires Windows")
    script = ("$ErrorActionPreference='Stop'; "
              "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
              "Get-PnpDevice -Class Bluetooth | Select-Object FriendlyName,InstanceId | ConvertTo-Json -Compress")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, timeout=20, check=True,
                            encoding="utf-8", errors="strict")
    return parse_devices(result.stdout)


def select_device(address=None, *, ask=input, log=print, discover=list_devices):
    """An explicit --mac or an interactive choice is required, even for one device."""
    if address is not None:
        return normalize_address(address)
    try:
        devices = discover()
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        log("Could not list Windows Bluetooth devices. Enter the address manually.")
        devices = []
    if devices:
        log("Select your earbuds from Windows Bluetooth device records:")
        for i, (mac, name) in enumerate(devices, 1):
            log(f"  {i}. {name} [{mac}]")
    else:
        log("No Classic Bluetooth device records found. Pair your earbuds in Windows Settings first.")
    log("  M. Enter Bluetooth address manually")
    log("  Q. Cancel")
    while True:
        choice = ask("Select device: ").strip()
        if not choice or choice.casefold() == "q":
            raise KeyboardInterrupt
        if choice.casefold() == "m":
            raw = ask("Bluetooth address (blank to cancel): ").strip()
            if not raw:
                raise KeyboardInterrupt
            try:
                return normalize_address(raw)
            except ValueError as exc:
                log(str(exc))
        elif re.fullmatch(r"[0-9]{1,6}", choice) and 1 <= int(choice) <= len(devices):
            return devices[int(choice) - 1][0]
        else:
            log("Invalid selection.")
