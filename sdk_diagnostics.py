"""Redacted, read-only SDK conversion diagnostics; never authorizes an SDK.

Reference format: {"schema": 1, "classes": {entry: {"sha256": ..., "size": ...}}}.
Hashes and sizes describe canonicalize_class output. No class contents,
filesystem paths, environment values, or Bluetooth information are recorded.
"""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import zipfile

from sdk_fingerprint import canonicalize_class

_ENTRY = re.compile(r"com/airoha/(?:[A-Za-z0-9_$-]+/)*[A-Za-z0-9_$-]+\.class")
_HASH = re.compile(r"[0-9a-f]{64}")
_OPTION = re.compile(
    r"(?:-Xm[sx][0-9]{1,6}[kKmMgG]|-XX:\+Unlock(?:Experimental|Diagnostic)VMOptions|"
    r"-XX:hashCode=[0-5]|-D(?:file.encoding=UTF-8|user.language=en|user.country=US|user.timezone=UTC))"
)
_REASONS = {"fingerprint_mismatch", "class_validation_error", "conversion_failed", "cached_sdk_mismatch"}


def _aggregate(classes):
    digest = hashlib.sha256()
    for entry, details in sorted(classes.items()):
        digest.update(entry.encode("utf-8") + b"\0" + bytes.fromhex(details["sha256"]))
    return digest.hexdigest()


def _reference(manifest, expected):
    if not isinstance(expected, str) or not _HASH.fullmatch(expected):
        raise ValueError("Invalid reference aggregate")
    if not isinstance(manifest, dict):
        path = Path(manifest)
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Reference manifest too large")
        manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or type(manifest.get("schema")) is not int or manifest["schema"] != 1:
        raise ValueError("Invalid reference schema")
    classes = manifest.get("classes")
    if not isinstance(classes, dict) or not 1 <= len(classes) <= 10000:
        raise ValueError("Invalid reference class list")
    clean = {}
    for entry, value in classes.items():
        if (not isinstance(entry, str) or not _ENTRY.fullmatch(entry) or not isinstance(value, dict)
                or not isinstance(value.get("sha256"), str) or not _HASH.fullmatch(value["sha256"])
                or type(value.get("size")) is not int or not 10 <= value["size"] <= 16 * 1024 * 1024):
            raise ValueError("Invalid reference class metadata")
        clean[entry] = {"sha256": value["sha256"], "size": value["size"]}
    if _aggregate(clean) != expected:
        raise ValueError("Reference manifest aggregate mismatch")
    return clean


def _candidate(path):
    result = {"entries": None, "names": set(), "classes": {}, "errors": {},
              "error_kind": None, "aggregate": None, "unexpected": 0, "duplicates": 0}
    try:
        with zipfile.ZipFile(path) as source:
            entries = source.infolist()
            result["entries"] = len(entries)
            if len(entries) > 10000 or sum(item.file_size for item in entries) > 128 * 1024 * 1024:
                raise ValueError("Candidate archive exceeds diagnostic limits")
            counts = Counter(item.filename for item in entries)
            result["duplicates"] = sum(count - 1 for count in counts.values())
            result["names"] = {name for name in counts if _ENTRY.fullmatch(name)}
            result["unexpected"] = sum(not _ENTRY.fullmatch(item.filename) for item in entries)
            if result["duplicates"] or result["unexpected"]:
                result["error_kind"] = "InvalidArchiveEntries"
            for item in sorted(entries, key=lambda member: member.filename):
                entry = item.filename
                if entry not in result["names"]:
                    continue  # Never copy unrecognized ZIP filenames into a report.
                if counts[entry] != 1:
                    result["errors"][entry] = "DuplicateEntry"
                    continue
                try:
                    if item.file_size > 16 * 1024 * 1024:
                        raise ValueError("Candidate class exceeds diagnostic limit")
                    data = canonicalize_class(source.read(item), expected_name=entry[:-6])
                    result["classes"][entry] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                except Exception as exc:
                    result["errors"][entry] = type(exc).__name__
            if result["errors"] and result["error_kind"] is None:
                result["error_kind"] = "ClassValidationError"
            if result["error_kind"] is None:
                result["aggregate"] = _aggregate(result["classes"])
    except Exception as exc:
        result["error_kind"] = type(exc).__name__
    return result


def write_sdk_diagnostic(runtime, reference_manifest, expected_aggregate, candidate, *, reason, fixed_options):
    """Write runtime/sdk-check.json atomically and return its Path.

    Invalid manifests or candidates become error-kind codes, never exception
    messages. Only constant, whitelisted JVM options are included. This report
    does not replace or relax the launcher's independent SDK validation gate.
    """
    reference, reference_error = None, None
    try:
        reference = _reference(reference_manifest, expected_aggregate)
    except Exception as exc:
        reference_error = type(exc).__name__
    actual = _candidate(candidate)
    supplied = fixed_options if isinstance(fixed_options, (list, tuple)) else []
    options = [item for item in supplied if isinstance(item, str) and _OPTION.fullmatch(item)]
    report = {
        "schema": 1, "diagnostic_only": True, "phase": "sdk_conversion",
        "reason": reason if isinstance(reason, str) and reason in _REASONS else "unspecified",
        "fixed_options": options, "excluded_option_count": len(supplied) - len(options),
        "expected_aggregate": expected_aggregate if isinstance(expected_aggregate, str) and _HASH.fullmatch(expected_aggregate) else None,
        "actual_aggregate": actual["aggregate"],
        "reference_valid": reference is not None, "reference_error_kind": reference_error,
        "candidate_error_kind": actual["error_kind"],
        "comparison_available": reference is not None and actual["entries"] is not None,
        "fingerprints_match": False, "missing": [], "extra": [], "differences": [],
        "counts": {"expected": len(reference) if reference is not None else None,
                   "actual": actual["entries"], "parsed": len(actual["classes"]),
                   "unexpected_entries": actual["unexpected"], "duplicate_entries": actual["duplicates"],
                   "unreadable": len(actual["errors"]), "unchanged": 0, "changed": 0},
        "class_errors": actual["errors"],
    }
    if report["comparison_available"]:
        report["missing"] = sorted(reference.keys() - actual["names"])
        report["extra"] = sorted(actual["names"] - reference.keys())
        for entry in sorted(reference.keys() | actual["names"]):
            expected, observed = reference.get(entry), actual["classes"].get(entry)
            if expected is not None and expected == observed:
                report["counts"]["unchanged"] += 1
                continue
            status = ("missing" if entry not in actual["names"] else "unreadable" if entry in actual["errors"]
                      else "extra" if expected is None else "changed")
            if status == "changed":
                report["counts"]["changed"] += 1
            report["differences"].append({"entry": entry, "status": status,
                "expected_sha256": expected["sha256"] if expected else None,
                "actual_sha256": observed["sha256"] if observed else None,
                "expected_size": expected["size"] if expected else None,
                "actual_size": observed["size"] if observed else None})
        report["fingerprints_match"] = (actual["error_kind"] is None and not report["differences"]
                                         and actual["aggregate"] == expected_aggregate)
    directory = Path(runtime)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "sdk-check.json"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target
