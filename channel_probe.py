"""Enumerate SDP endpoints, then query HR status on advertised SPP channels.

No firmware, storage, reset, NV-key or update-preparation commands are present.
Only the selected device is queried. Native SDP runs in a bounded subprocess
because Windows service discovery has no synchronous timeout parameter.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID

from hr_status import query_status
from device_picker import select_device
from win_rfcomm import _address, connect_channel

SPP_UUID = "00001101-0000-1000-8000-00805f9b34fb"
AIROHA_UUID = "00000000-0000-0000-0099-aabbccddeeff"
RESULT_NAME = "hr-channel-report.txt"
SDP_SECONDS = 25.0
TOTAL_SECONDS = 150.0
MAX_TEST_CHANNELS = 4


def canonical_mac(value):
    addr = _address(value, SPP_UUID)
    raw = "%012X" % addr.btAddr
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def worker(mac, service_uuid):
    from win_sdp import discover_services
    try:
        result = discover_services(mac, service_uuid)
    except Exception as exc:
        result = {"address": mac, "service_uuid": service_uuid, "channels": [],
                  "records": [], "complete": False, "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=True))
    return 0


def discover_bounded(mac, service_uuid, *, seconds, log):
    command = [sys.executable, str(Path(__file__).resolve()), "--sdp-worker",
               service_uuid, "--mac", mac]
    failed = {"address": mac, "service_uuid": service_uuid, "records": [],
              "channels": [], "complete": False, "errors": []}
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=creation_flags)
    deadline = time.monotonic() + seconds
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                process.kill()
                process.communicate()
                failed["errors"] = ["SDP timeout after %.0f seconds" % seconds]
                return failed
            try:
                stdout, stderr = process.communicate(timeout=min(5.0, remaining))
                break
            except subprocess.TimeoutExpired:
                log("Windows is still discovering advertised services ...")
        if process.returncode != 0:
            failed["errors"] = ["SDP subprocess exited with code %s" % process.returncode]
            failed["worker_error"] = stderr.decode("utf-8", errors="replace")[-1500:]
            return failed
        if len(stdout) > 256 * 1024:
            failed["errors"] = ["SDP output exceeds the limit"]
            return failed
        result = json.loads(stdout.decode("utf-8-sig"))
        if not isinstance(result, dict):
            raise ValueError("SDP output is not an object")
        if canonical_mac(result.get("address", "")) != mac:
            raise ValueError("SDP output belongs to a different device")
        if UUID(result.get("service_uuid", "")) != UUID(service_uuid):
            raise ValueError("SDP output belongs to a different service")
        channels = result.get("channels")
        if not isinstance(channels, list) or not all(
            isinstance(c, int) and not isinstance(c, bool) and 1 <= c <= 30
            for c in channels
        ):
            raise ValueError("SDP output has invalid channels")
        result["channels"] = list(dict.fromkeys(channels))
        return result
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.communicate()
        raise


def probe_channels(mac, channels, *, deadline, log, connector=connect_channel,
                   query=query_status, clock=time.monotonic, results=None):
    """Only channels supplied by the validated standard-SPP lookup may reach here."""
    unique = list(dict.fromkeys(channels))
    if not all(isinstance(c, int) and not isinstance(c, bool) and 1 <= c <= 30 for c in unique):
        raise ValueError("Invalid advertised SPP channel")
    if results is None:
        results = []
    for channel in unique[:MAX_TEST_CHANNELS]:
        if deadline - clock() < 1:
            break
        attempt = {"requested_channel": channel, "connected": False}
        results.append(attempt)
        log("Connecting to advertised SPP channel %d (authenticated and encrypted)" % channel)
        try:
            with connector(mac, channel, timeout=min(8.0, deadline - clock()), secure=True) as link:
                attempt["connected"] = True
                attempt["reported_peer_channel"] = link.peer_channel
                attempt["peer_info"] = link.peer_info_error
                if link.peer_address and link.peer_address != mac:
                    raise ValueError("Windows reports a different target address")
                if link.peer_channel is not None and link.peer_channel != channel:
                    raise ValueError("Windows reports a channel other than the requested channel")
                remaining = deadline - clock()
                if remaining <= 0:
                    attempt["end"] = "overall_time_limit"
                    break
                log("Channel %d connected; requesting HR status" % channel)
                attempt["status"] = query(link, seconds=min(9.0, remaining), log=log)
                status = attempt["status"]
                log("Channel %d: %d response bytes; VER=%s" % (
                    channel, status["bytes_received"], ", ".join(status["versions"]) or "not received"))
        except (OSError, ValueError) as exc:
            attempt["end"] = "connection_error"
            attempt["error"] = str(exc)
            log("Channel %d: %s" % (channel, exc))
        if attempt.get("status", {}).get("full_profiles"):
            break
    return results


def conclusion(report):
    attempts = report.get("attempts", [])
    profiles = list(dict.fromkeys(v for a in attempts
                                  for v in a.get("status", {}).get("full_profiles", [])))
    if len(profiles) > 1:
        return "Conflicting firmware profiles; identification is ambiguous: " + ", ".join(profiles)
    if profiles:
        return "Complete firmware profile received: " + ", ".join(profiles)
    channels = report.get("spp", {}).get("channels", [])
    if not channels:
        return "No valid SPP channel found; no status commands sent."
    if not report.get("spp", {}).get("complete"):
        return "No complete profile; the SDP service list is incomplete. Additional advertised channels may exist."
    completed = {a["requested_channel"] for a in attempts
                 if a.get("status", {}).get("end") in ("time_limit", "peer_closed")}
    if len(completed) < len(channels):
        return "No complete profile; not all advertised SPP channels could be checked."
    if len(channels) == 1:
        return "One SPP channel found and checked; no complete profile. No alternative advertised SPP channel."
    return "All advertised SPP channels checked; no complete firmware profile received."


def render(report):
    lines = ["HR Windows channel probe - result", "Time: " + report["time"],
             "Target: " + report["address"],
             "Only SDP services and HR status queried; no firmware changed.", ""]
    for key, label in (("spp", "Standard SPP status service"), ("airoha", "Airoha service (SDP only)")):
        result = report.get(key, {})
        lines += [label + ":",
                  "  Advertised channels: " + (", ".join(map(str, result.get("channels", []))) or "none found"),
                  "  SDP lookup complete: " + ("yes" if result.get("complete") else "no")]
        for error in result.get("errors", []):
            lines.append("  Note: " + str(error))
    shared = sorted(set(report.get("spp", {}).get("channels", [])) &
                    set(report.get("airoha", {}).get("channels", [])))
    if shared:
        lines += ["", "Both service identifiers advertise shared channels: " + ", ".join(map(str, shared)),
                  "This alone does not establish a wrong device or incompatible protocol."]
    lines += ["", conclusion(report)]
    for error in report.get("errors", []):
        lines.append("Note: " + str(error))
    lines += ["", "A successful send call confirms acceptance by Windows only.",
              "A received profile does not by itself authorize a firmware image.",
              "Earbud names, serial numbers and other HR status values are not stored by this probe.",
              "The report includes SDP service names and the selected Bluetooth address; review and redact before sharing.",
              "", "Technical details:", json.dumps(report, ensure_ascii=False, indent=2)]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Targeted SDP channel and HR profile probe for Windows")
    parser.add_argument("--mac", help="Explicit Bluetooth address; otherwise select interactively")
    parser.add_argument("--sdp-worker", choices=(SPP_UUID, AIROHA_UUID), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.sdp_worker and not args.mac:
            parser.error("--sdp-worker requires --mac")
        mac = canonical_mac(args.mac) if args.sdp_worker else select_device(args.mac)
    except KeyboardInterrupt:
        print("Cancelled.")
        return 1
    except (ValueError, TypeError) as exc:
        parser.error(str(exc))
    if args.sdp_worker:
        return worker(mac, args.sdp_worker)
    started = time.monotonic()
    report = {"tool": "HR Windows channel probe 1.0", "time": datetime.now().astimezone().isoformat(timespec="seconds"),
              "address": mac, "read_only": True, "attempts": [], "errors": []}

    def log(message):
        print("[%6.2fs] %s" % (time.monotonic() - started, message), flush=True)

    print("HR Windows channel probe - discover services, then query AT+CB on advertised SPP channels.")
    print("No firmware is installed. Press Ctrl+C to cancel.", flush=True)
    try:
        if os.name != "nt":
            raise OSError("This program requires Windows with Bluetooth.")
        for key, uuid, label in (("spp", SPP_UUID, "standard SPP status service"),
                                 ("airoha", AIROHA_UUID, "Airoha service")):
            log("Discovering advertised channels for the " + label)
            report[key] = discover_bounded(mac, uuid, seconds=SDP_SECONDS, log=log)
            log("Advertised channels: " + (", ".join(map(str, report[key]["channels"])) or "none found"))
        report["attempts"] = probe_channels(mac, report["spp"]["channels"],
                                             deadline=started + TOTAL_SECONDS, log=log,
                                             results=report["attempts"])
    except KeyboardInterrupt:
        report["errors"].append("Cancelled by user.")
    except Exception as exc:
        report["errors"].append(str(exc))
    report["seconds"] = round(time.monotonic() - started, 3)
    output = render(report)
    print("\n" + output.split("\nTechnical details:\n", 1)[0])
    path = Path(__file__).resolve().with_name(RESULT_NAME)
    try:
        path.write_text(output, encoding="utf-8-sig")
    except OSError as exc:
        print("Could not save result file: %s" % exc)
        return 2
    print("Saved: " + str(path))
    return 0 if not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
