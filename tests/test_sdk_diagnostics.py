"""Original synthetic class fixtures; no firmware or vendor bytecode included."""

import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import warnings
import zipfile

from sdk_diagnostics import write_sdk_diagnostic


def java_class(name, content=b"example"):
    def utf8(value):
        return b"\x01" + struct.pack(">H", len(value)) + value
    pool = (utf8(name.encode()) + b"\x07\0\x01" + utf8(b"java/lang/Object")
            + b"\x07\0\x03" + utf8(content) + b"\x08\0\x05")
    return b"\xca\xfe\xba\xbe\0\0\0\x34\0\x07" + pool + struct.pack(">HHHHHHH", 0x21, 2, 4, 0, 0, 0, 0)


def manifest(classes):
    metadata = {name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
                for name, data in classes.items()}
    digest = hashlib.sha256()
    for entry, details in sorted(metadata.items()):
        digest.update(entry.encode() + b"\0" + bytes.fromhex(details["sha256"]))
    return {"schema": 1, "classes": metadata}, digest.hexdigest()


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="private-user-path-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "private-candidate.tmp"
        self.classes = {"com/airoha/A.class": java_class("com/airoha/A", b"PRIVATE-SERIAL-NEVER-LOG"),
                        "com/airoha/B.class": java_class("com/airoha/B")}
        self.reference, self.expected = manifest(self.classes)

    def candidate(self, classes):
        with zipfile.ZipFile(self.path, "w") as archive:
            for name, data in classes.items():
                archive.writestr(name, data)

    def report(self, **options):
        args = {"reason": "fingerprint_mismatch", "fixed_options": ["-XX:+UnlockExperimentalVMOptions", "-XX:hashCode=2"]}
        args.update(options)
        path = write_sdk_diagnostic(self.root, self.reference, self.expected, self.path, **args)
        self.assertEqual(path, self.root / "sdk-check.json")
        text = path.read_text(encoding="utf-8")
        self.assertNotIn(str(self.root), text)
        self.assertNotIn("PRIVATE-SERIAL-NEVER-LOG", text)
        self.assertFalse((self.root / "sdk-check.json.tmp").exists())
        return json.loads(text)

    def test_exact_match_is_diagnostic_and_does_not_change_archive(self):
        self.candidate(self.classes)
        before = self.path.read_bytes()
        result = self.report()
        self.assertTrue(result["diagnostic_only"])
        self.assertTrue(result["reference_valid"])
        self.assertTrue(result["fingerprints_match"])
        self.assertEqual(result["actual_aggregate"], self.expected)
        self.assertEqual(result["counts"]["unchanged"], 2)
        self.assertEqual(result["differences"], [])
        self.assertEqual(before, self.path.read_bytes())

    def test_changed_missing_extra_classes_get_precise_hashes(self):
        changed = java_class("com/airoha/A", b"different table")
        self.candidate({"com/airoha/A.class": changed, "com/airoha/C.class": java_class("com/airoha/C")})
        result = self.report()
        self.assertEqual(result["missing"], ["com/airoha/B.class"])
        self.assertEqual(result["extra"], ["com/airoha/C.class"])
        self.assertEqual(result["counts"]["changed"], 1)
        first = result["differences"][0]
        self.assertEqual(first["actual_sha256"], hashlib.sha256(changed).hexdigest())
        self.assertEqual(first["expected_sha256"], self.reference["classes"]["com/airoha/A.class"]["sha256"])
        self.assertFalse(result["fingerprints_match"])

    def test_manifest_path_and_digest_validation(self):
        self.candidate(self.classes)
        reference_file = self.root / "private-reference.json"
        reference_file.write_text(json.dumps(self.reference), encoding="utf-8")
        self.reference = reference_file
        self.assertTrue(self.report()["reference_valid"])
        self.expected = "0" * 64
        result = self.report()
        self.assertFalse(result["reference_valid"])
        self.assertEqual(result["reference_error_kind"], "ValueError")
        self.assertFalse(result["comparison_available"])
        self.assertFalse(result["fingerprints_match"])

    def test_bad_zip_and_missing_candidate_return_only_error_kind(self):
        result = self.report()
        self.assertEqual(result["candidate_error_kind"], "FileNotFoundError")
        self.path.write_bytes(b"not a ZIP: PRIVATE-SERIAL-NEVER-LOG")
        result = self.report()
        self.assertEqual(result["candidate_error_kind"], "BadZipFile")
        self.assertIsNone(result["actual_aggregate"])
        self.assertFalse(result["comparison_available"])

    def test_malformed_class_is_unreadable_not_missing(self):
        data = dict(self.classes)
        data["com/airoha/A.class"] = b"truncated private content"
        self.candidate(data)
        result = self.report()
        self.assertEqual(result["class_errors"], {"com/airoha/A.class": "ValueError"})
        self.assertEqual(result["missing"], [])
        self.assertIsNone(result["actual_aggregate"])
        self.assertEqual(result["differences"][0]["status"], "unreadable")

    def test_unknown_archive_names_and_duplicates_are_not_accepted(self):
        self.candidate(self.classes)
        with zipfile.ZipFile(self.path, "a") as archive, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("com/airoha/A.class", self.classes["com/airoha/A.class"])
            archive.writestr("C:/Users/PRIVATE-SERIAL-NEVER-LOG/private.txt", b"private")
        result = self.report()
        self.assertEqual(result["counts"]["duplicate_entries"], 1)
        self.assertEqual(result["counts"]["unexpected_entries"], 1)
        self.assertEqual(result["candidate_error_kind"], "InvalidArchiveEntries")
        self.assertIsNone(result["actual_aggregate"])

    def test_arbitrary_reason_or_jvm_options_cannot_leak_private_values(self):
        self.candidate(self.classes)
        result = self.report(reason="PRIVATE-SERIAL-NEVER-LOG", fixed_options=[
            "-XX:hashCode=2", "-Xmx1536m", "-Duser.home=C:/Users/PRIVATE-SERIAL-NEVER-LOG",
            "-javaagent:PRIVATE-SERIAL-NEVER-LOG", "--token=PRIVATE-SERIAL-NEVER-LOG"])
        self.assertEqual(result["reason"], "unspecified")
        self.assertEqual(result["fixed_options"], ["-XX:hashCode=2", "-Xmx1536m"])
        self.assertEqual(result["excluded_option_count"], 3)

    def test_invalid_reference_names_are_not_copied(self):
        self.candidate(self.classes)
        self.reference["classes"]["C:/Users/PRIVATE-SERIAL-NEVER-LOG"] = {"sha256": "0" * 64, "size": 50}
        result = self.report()
        self.assertFalse(result["reference_valid"])
        self.assertEqual(result["reference_error_kind"], "ValueError")
        self.assertEqual(result["differences"], [])


if __name__ == "__main__":
    unittest.main()
