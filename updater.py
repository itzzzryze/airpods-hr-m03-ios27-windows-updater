"""Experimental Windows launcher for the original M03 Airoha update engine.

This program is intentionally separate from read-only diagnostic tools. It has
two explicit actions: stock V008->V012, and the published patch on exact V012.
It never expands the community patch's source-profile allowlist to V008.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from channel_probe import AIROHA_UUID, SPP_UUID, discover_bounded
from device_picker import select_device
from device_settings import snapshot_settings, restore_settings
from hr_status import query_status
from native_bridge import NativeBridge
from prepare_runtime import DOWNLOADS, PATCH_SHA, PATCH_SIZE, SDK_AGGREGATE, sdk_fingerprint, sha256
from win_rfcomm import connect_channel

SOURCE_V008 = "A5G_BY_G23_M03_ST_008_20250331_L"
TARGET_V012 = "A5G_BY_G23_M03_ST_012_20250707_L"


def action_spec(action, profile):
    if action == "official" and profile == SOURCE_V008:
        return {"label": "Stock M03-ST firmware V012", "target": TARGET_V012,
                "size": DOWNLOADS["stock"]["size"], "sha256": DOWNLOADS["stock"]["sha256"]}
    if action == "patch" and profile == TARGET_V012:
        return {"label": "Published M03-ST iOS 27 patch for V012", "target": TARGET_V012,
                "size": PATCH_SIZE, "sha256": PATCH_SHA}
    raise ValueError("This action is not supported for the detected firmware profile: " + profile)


def read_identity(mac, log=print):
    spp = discover_bounded(mac, SPP_UUID, seconds=25, log=log)
    vendor = discover_bounded(mac, AIROHA_UUID, seconds=25, log=log)
    if len(vendor["channels"]) != 1 or not vendor.get("complete"):
        raise ValueError("Could not uniquely and completely resolve the Airoha update channel")
    channels = spp["channels"]
    if not channels or not spp.get("complete") or len(channels) > 4:
        raise ValueError("Could not completely resolve the advertised SPP status channels")
    # Prefer real advertised endpoints that are distinct from the binary service.
    order = [c for c in channels if c not in vendor["channels"]]
    order += [c for c in channels if c in vendor["channels"]]
    for channel in order:
        try:
            with connect_channel(mac, channel, timeout=8, secure=True) as link:
                if link.peer_address not in (None, mac):
                    raise ValueError("Bluetooth target address mismatch")
                status = query_status(link, seconds=9)
        except OSError as exc:
            log("Status channel %s is unreachable (%s); trying the remaining advertised channels." %
                (channel, type(exc).__name__))
            continue
        profiles = status["full_profiles"]
        if len(profiles) > 1:
            raise ValueError("Received conflicting firmware profiles")
        if profiles:
            return {"mac": mac, "profile": profiles[0], "status_channel": channel,
                    "update_channel": vendor["channels"][0]}
    raise ValueError("No complete HR firmware profile received")


def read_settings(identity):
    with connect_channel(identity["mac"], identity["status_channel"], timeout=8, secure=True) as link:
        snapshot = snapshot_settings(link, identity["mac"])
    if snapshot["profile"] != identity["profile"]:
        raise ValueError("Firmware profile changed during the query")
    if not snapshot["complete"]:
        absent = sorted(set(snapshot["missing"]) | set(snapshot["invalid"]))
        raise ValueError("Could not back up all device settings. Missing or invalid fields: " + ", ".join(absent))
    return snapshot


def validate_runtime(base, action, spec):
    base = Path(base).resolve()
    info_path = base / "runtime" / "paths.json"
    if not info_path.is_file():
        raise ValueError("Runtime is missing. Run 00_PREPARE.bat first.")
    paths = json.loads(info_path.read_text(encoding="utf-8"))
    java, sdk = Path(paths["java"]), Path(paths["sdk"])
    if not java.is_file() or sdk_fingerprint(sdk) != SDK_AGGREGATE:
        raise ValueError("Java/SDK runtime is missing or differs from the verified build")
    adapter = base / "adapter.jar"
    manifest = json.loads((base / "release.json").read_text(encoding="utf-8"))
    if sha256(adapter) != manifest["adapter_sha256"]:
        raise ValueError("Desktop adapter does not match its release checksum")
    firmware = Path(paths[action])
    if not firmware.is_file() or firmware.stat().st_size != spec["size"] or sha256(firmware) != spec["sha256"]:
        raise ValueError("Firmware file does not match the selected package size and SHA-256")
    return {"java": java, "sdk": sdk, "adapter": adapter, "firmware": firmware}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sdk_update(mac, paths, report, log=print, *, initial_channel=None):
    messages = queue.Queue()
    bridge_events = []

    def bridge_event(kind, detail):
        bridge_events.append({"event": kind, "detail": detail})
        messages.put({"event": "BRIDGE_" + kind.upper(), "detail": detail})

    bridge = NativeBridge(mac, initial_channel=initial_channel, event=bridge_event)
    bridge.start()
    command = [str(paths["java"]), "-cp", os.pathsep.join((str(paths["adapter"]), str(paths["sdk"]))),
               "hr.bridge.RunFotaMain", "--execute-fota", "--address", mac,
               "--port", str(bridge.port), "--token", bridge.token,
               "--left", str(paths["firmware"]), "--right", str(paths["firmware"]),
               "--timeout-seconds", "1800"]
    process = None
    events = []
    seen = set()
    cancelled = False
    cancel_deadline = None
    deadline = time.monotonic() + 1845
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)

        def capture(source, stderr=False):
            for line in source:
                if stderr:
                    messages.put({"event": "JAVA_STDERR", "detail": line.rstrip()[:1000]})
                else:
                    try:
                        item = json.loads(line)
                        if not isinstance(item, dict) or not isinstance(item.get("event"), str):
                            raise ValueError("Invalid SDK event")
                        messages.put(item)
                    except (ValueError, TypeError):
                        messages.put({"event": "JAVA_OUTPUT", "detail": line.rstrip()[:1000]})

        captures = []
        for source, stderr in ((process.stdout, False), (process.stderr, True)):
            thread = threading.Thread(target=capture, args=(source, stderr), daemon=True)
            captures.append(thread)
            thread.start()
        while process.poll() is None or any(t.is_alive() for t in captures) or not messages.empty():
            try:
                if time.monotonic() > deadline or (cancel_deadline is not None and time.monotonic() > cancel_deadline):
                    report["emergency_termination"] = True
                    process.kill()
                    raise TimeoutError("The update engine did not confirm completion or cancellation")
                try:
                    item = messages.get(timeout=0.25)
                except queue.Empty:
                    continue
                if len(events) < 4000:
                    events.append(item)
                event, detail = item["event"], str(item.get("detail", ""))
                seen.add(event)
                if event == "PROGRESS":
                    log("Progress: " + detail)
                elif event == "TRANSFER_COMPLETE":
                    log("Both transfers confirmed. Final firmware verification and application in progress ...")
                elif event == "COMMIT_COMPLETE":
                    log("Restart initiated; awaiting reconnection and status verification ...")
                elif event == "DEVICE_REBOOTED":
                    log("SDK confirmed restart and status of both earbuds.")
                elif event in ("FAILED", "CANCEL_REQUESTED", "CANCELLED"):
                    log(event + ": " + detail)
            except KeyboardInterrupt:
                if not cancelled:
                    cancelled = True
                    cancel_deadline = time.monotonic() + 35
                    log("Requesting controlled cancellation from the original update engine ...")
                    try:
                        process.stdin.write("CANCEL\n")
                        process.stdin.flush()
                    except (OSError, BrokenPipeError):
                        pass
        code = process.wait(timeout=5)
        required = {"TRANSFER_COMPLETE", "COMMIT_STARTED", "COMMIT_COMPLETE", "DEVICE_REBOOTED"}
        report["sdk_exit"] = code
        report["sdk_lifecycle_complete"] = code == 0 and required <= seen and "FAILED" not in seen and not cancelled
        if not report["sdk_lifecycle_complete"]:
            raise RuntimeError("The update engine did not confirm a complete successful lifecycle. Do not retry automatically.")
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        bridge.close()
        report["sdk_events"] = events
        report["bridge"] = {"sessions": bridge.session_count, "tx_bytes": bridge.tx_bytes,
                            "rx_bytes": bridge.rx_bytes, "events": bridge_events, "errors": bridge.errors}


def run(action, mac, base, *, confirm=input, log=print):
    base = Path(base).resolve()
    if os.name != "nt":
        raise OSError("This program requires Windows. Use the separate offline tests for development.")
    log("Reading current firmware profile and Bluetooth services ...")
    identity = read_identity(mac, log)
    log("Detected profile: " + identity["profile"])
    if action == "status":
        log("Status channel: %s; Airoha update channel: %s" %
            (identity["status_channel"], identity["update_channel"]))
        if identity["profile"] == SOURCE_V008:
            log("Supported stock upgrade: V008 -> V012. Run 00_PREPARE.bat, then 01_STOCK_V012.bat.")
        elif identity["profile"] == TARGET_V012:
            log("Already on V012. Test iPhone pairing before considering the optional patch.")
        else:
            log("Firmware updates are not supported for this exact profile. Do not force an image.")
        return {"identity": identity, "read_only": True}
    spec = action_spec(action, identity["profile"])
    paths = validate_runtime(base, action, spec)
    log("Reading and backing up existing device settings ...")
    snapshot = read_settings(identity)
    batteries = snapshot["battery_percent"][:2]
    if any(v is None or v < 50 for v in batteries):
        raise ValueError("Both earbuds must report at least 50% battery; received: " + str(batteries))
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = base / "private_backups" / (stamp + ".json")
    write_json(backup_path, snapshot)
    log("Existing settings backed up locally. Do not upload this private file.")
    log("")
    log("SOURCE: " + identity["profile"])
    log("TARGET: " + spec["label"])
    log("PACKAGE: " + str(spec["size"]) + " bytes; SHA-256 " + spec["sha256"])
    log("BATTERY: " + str(batteries[0]) + "% / " + str(batteries[1]) + "%")
    log("Experimental Windows port. Stock V008 to V012 has one reported successful physical test; this public refactor has not been hardware-tested.")
    log("A failed firmware update may brick the earbuds. Keep both out of the case.")
    answer = confirm("Type INSTALL to start this exact update, or press Enter to cancel: ")
    if answer.strip() != "INSTALL":
        log("Cancelled; no firmware or settings write operation started.")
        return {"cancelled_before_write": True}
    # Re-check files immediately before opening the write-capable bridge.
    paths = validate_runtime(base, action, spec)
    log("Rechecking the current device profile before writing ...")
    confirmed = read_identity(mac, log)
    if confirmed["profile"] != identity["profile"] or confirmed["update_channel"] != identity["update_channel"]:
        raise ValueError("Device profile or update channel changed; no write started")
    snapshot = read_settings(confirmed)
    if any(v is None or v < 50 for v in snapshot["battery_percent"][:2]):
        raise ValueError("The newly measured battery level is too low for the update")
    write_json(backup_path, snapshot)
    report = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
              "action": action, "address": mac, "source_profile": identity["profile"],
              "target_profile": spec["target"], "firmware_sha256": spec["sha256"],
              "successful": False, "settings_restore": None}
    report_path = base / "private_reports" / (stamp + "_" + action + ".json")
    write_json(report_path, report)
    try:
        log("Starting the original Airoha update flow for both earbuds ...")
        sdk_update(mac, paths, report, log, initial_channel=confirmed["update_channel"])
        log("Verifying firmware profile after reboot ...")
        updated = read_identity(mac, log)
        report["post_profile"] = updated["profile"]
        if updated["profile"] != spec["target"]:
            raise ValueError("Unexpected firmware profile after the update: " + updated["profile"])
        log("Checking saved settings and restoring any necessary differences ...")
        with connect_channel(mac, updated["status_channel"], timeout=8, secure=True) as link:
            report["settings_restore"] = restore_settings(link, snapshot, mac)
        if not report["settings_restore"]["ok"]:
            raise RuntimeError("Firmware lifecycle completed, but settings restoration was not fully confirmed. Keep the report.")
        report["successful"] = True
        log("SUCCESS: update lifecycle, restart, firmware profile and saved settings confirmed.")
        if action == "official":
            log("Disconnect Windows and test iPhone pairing now. If pairing and audio work, STOP. The community patch is optional and is not included in stock V012.")
        else:
            log("Disconnect Windows and pair the earbuds with your iPhone. The displayed firmware version remains V012.")
    except BaseException as exc:
        report["error"] = type(exc).__name__ + ": " + str(exc)
        raise
    finally:
        write_json(report_path, report)
        log("Private technical report (review and redact before sharing): " + str(report_path))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Experimental Windows updater for HR M03-ST V008/V012")
    parser.add_argument("action", choices=("status", "official", "patch"))
    parser.add_argument("--mac", help="Explicit Bluetooth address; otherwise select interactively")
    args = parser.parse_args(argv)
    try:
        if os.name != "nt":
            raise OSError("This program requires Windows")
        mac = select_device(args.mac)
        print("Selected device: " + mac, flush=True)
        run(args.action, mac, Path(__file__).resolve().parent,
            log=lambda message: print(message, flush=True))
    except KeyboardInterrupt:
        print("Cancelled.")
        return 1
    except Exception as exc:
        print("STOP: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
