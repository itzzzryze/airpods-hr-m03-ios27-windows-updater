"""Launcher policy tests: no Bluetooth, downloads, JVM or firmware writes.

File integrity checks use real SHA-256 over temporary fixtures. Only the SDK
class fingerprint is stubbed; actual SDK interoperability has separate tests.
"""

from contextlib import ExitStack
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, MagicMock, patch

import updater


MAC = "02:00:00:00:00:01"
V008 = "A5G_BY_G23_M03_ST_008_20250331_L"
V012 = "A5G_BY_G23_M03_ST_012_20250707_L"
LIFECYCLE = ("TRANSFER_COMPLETE", "COMMIT_STARTED", "COMMIT_COMPLETE", "DEVICE_REBOOTED")


def identity(profile=V008, update_channel=3):
    return {"mac": MAC, "profile": profile, "status_channel": 11,
            "update_channel": update_channel}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class AllowlistTests(unittest.TestCase):
    def test_only_exact_source_profiles_select_the_two_expected_packages(self):
        official = updater.action_spec("official", V008)
        patched = updater.action_spec("patch", V012)
        self.assertEqual(official["target"], V012)
        self.assertEqual(official["size"], 1055094)
        self.assertEqual(official["sha256"], "c90ace5e4c4b3e56c55b87bc21e0f7b1a2f491d0ab7fe0f2295701452f1ff44f")
        self.assertEqual(patched["target"], V012)
        self.assertEqual(patched["size"], 1054532)
        self.assertEqual(patched["sha256"], "a6c5fab0d7cadf63cd9b78528a3b016ce3c90fc79caf044ef3d28d21e9eb0508")

        refused = [
            ("patch", V008), ("official", V012),
            ("patch", V012.replace("M03_ST", "M03_PLUS")),
            ("official", V008.replace("M03_ST", "M03_PLUS")),
            ("patch", V012.replace("_L", "_R")),
            ("patch", V012.replace("20250707", "20250708")),
            ("official", V008.lower()), ("patch", V012 + " "),
            ("other-action", V012),
        ]
        for action, profile in refused:
            with self.subTest(action=action, profile=profile), self.assertRaises(ValueError):
                updater.action_spec(action, profile)


class EndpointIdentityTests(unittest.TestCase):
    @staticmethod
    def endpoint(peer=MAC):
        context = MagicMock()
        context.__enter__.return_value = SimpleNamespace(peer_address=peer)
        context.__exit__.return_value = False
        return context

    def discovery(self):
        return patch.object(updater, "discover_bounded", side_effect=[
            {"channels": [3, 11], "complete": True},
            {"channels": [3], "complete": True},
        ])

    def test_unreachable_advertised_status_endpoint_falls_back_to_next_advertised_endpoint(self):
        for error in (OSError("unavailable"), TimeoutError("connect timeout")):
            with self.subTest(error=type(error).__name__), self.discovery(), \
                 patch.object(updater, "connect_channel", side_effect=[error, self.endpoint()]) as connector, \
                 patch.object(updater, "query_status", return_value={"full_profiles": [V008]}):
                result = updater.read_identity(MAC, log=lambda message: None)
                self.assertEqual([call.args[1] for call in connector.call_args_list], [11, 3])
                self.assertEqual(result["profile"], V008)
                self.assertEqual(result["status_channel"], 3)
                self.assertEqual(result["update_channel"], 3)

    def test_wrong_peer_and_conflicting_profiles_are_hard_failures_without_fallback(self):
        for peer, profiles in (("02:00:00:00:00:02", [V008]), (MAC, [V008, V012])):
            with self.subTest(peer=peer, profiles=profiles), self.discovery(), \
                 patch.object(updater, "connect_channel", return_value=self.endpoint(peer)) as connector, \
                 patch.object(updater, "query_status", return_value={"full_profiles": profiles}) as query:
                with self.assertRaises(ValueError):
                    updater.read_identity(MAC, log=lambda message: None)
                connector.assert_called_once()
                if peer != MAC:
                    query.assert_not_called()


class LauncherPolicyTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.base = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        runtime = self.base / "runtime"
        runtime.mkdir()
        self.java, self.sdk_file = runtime / "java.exe", runtime / "sdk.jar"
        self.java.write_bytes(b"not executable; fixture only")
        self.sdk_file.write_bytes(b"SDK aggregate checked by stub")
        self.firmware = self.base / "official.bin"
        self.firmware_bytes = b"test fixture firmware 012\x00\x01"
        self.firmware.write_bytes(self.firmware_bytes)
        self.adapter = self.base / "adapter.jar"
        self.adapter_bytes = b"test fixture adapter"
        self.adapter.write_bytes(self.adapter_bytes)
        (runtime / "paths.json").write_text(json.dumps({
            "java": str(self.java), "sdk": str(self.sdk_file),
            "official": str(self.firmware), "patch": str(self.firmware),
        }), encoding="utf-8")
        (self.base / "release.json").write_text(json.dumps({
            "adapter_sha256": digest(self.adapter_bytes),
        }), encoding="utf-8")
        # Replace this module's os binding, not global os.name: pathlib must
        # still construct native PosixPath instances on the test host.
        self.stack.enter_context(patch.object(updater, "os", SimpleNamespace(name="nt", pathsep=os.pathsep)))
        self.stack.enter_context(patch.object(updater, "DOWNLOADS", {"stock": {
            "size": len(self.firmware_bytes), "sha256": digest(self.firmware_bytes),
        }}))
        self.fingerprint = self.stack.enter_context(patch.object(
            updater, "sdk_fingerprint", return_value=updater.SDK_AGGREGATE))
        self.identities = self.stack.enter_context(patch.object(updater, "read_identity", return_value=identity()))
        self.snapshot = {
            "profile": V008, "complete": True, "missing": [], "invalid": {},
            "battery_percent": [80, 81, None],
            "values": {"SN": "PRIVATE_TEST_SERIAL", "CA": "PRIVATE_TEST_NAME"},
        }
        self.settings = self.stack.enter_context(patch.object(updater, "read_settings", return_value=self.snapshot))

        def sdk_success(mac, paths, report, log, **kwargs):
            report["sdk_lifecycle_complete"] = True

        self.sdk = self.stack.enter_context(patch.object(updater, "sdk_update", side_effect=sdk_success))
        self.restore = self.stack.enter_context(patch.object(updater, "restore_settings", return_value={"ok": True}))
        self.connect = self.stack.enter_context(patch.object(updater, "connect_channel"))
        self.bridge = self.stack.enter_context(patch.object(updater, "NativeBridge"))
        self.logs = []

    def launch(self, answer="INSTALL", action="official", confirm=None):
        return updater.run(action, MAC, self.base, confirm=confirm or (lambda prompt: answer), log=self.logs.append)

    def assert_no_device_write(self):
        self.sdk.assert_not_called()
        self.restore.assert_not_called()
        self.connect.assert_not_called()
        self.bridge.assert_not_called()

    def saved_report(self):
        reports = list((self.base / "private_reports").glob("*.json"))
        self.assertEqual(len(reports), 1)
        return json.loads(reports[0].read_text(encoding="utf-8"))

    def test_declined_confirmation_permits_only_local_backup_and_no_device_write(self):
        confirm = Mock(return_value="")
        result = self.launch(confirm=confirm)
        self.assertEqual(result, {"cancelled_before_write": True})
        confirm.assert_called_once()
        self.identities.assert_called_once()
        self.assert_no_device_write()
        self.assertEqual(len(list((self.base / "private_backups").glob("*.json"))), 1)
        self.assertFalse((self.base / "private_reports").exists())

    def test_v008_patch_is_rejected_before_confirmation_or_settings_access(self):
        confirm = Mock(return_value="INSTALL")
        with self.assertRaises(ValueError):
            self.launch(action="patch", confirm=confirm)
        confirm.assert_not_called()
        self.settings.assert_not_called()
        self.fingerprint.assert_not_called()
        self.assert_no_device_write()

    def test_changed_profile_or_update_endpoint_after_confirmation_cannot_start_sdk(self):
        for changed in (identity(V012), identity(update_channel=4)):
            with self.subTest(changed=changed):
                self.identities.reset_mock()
                self.settings.reset_mock()
                self.identities.side_effect = [identity(), changed]
                with self.assertRaisesRegex(ValueError, "changed"):
                    self.launch()
                self.assertEqual(self.identities.call_count, 2)
                self.settings.assert_called_once()
                self.assert_no_device_write()

    def test_real_firmware_and_adapter_hash_mismatches_stop_before_confirmation(self):
        for target, original, message in (
            (self.firmware, self.firmware_bytes, "Firmware file"),
            (self.adapter, self.adapter_bytes, "Desktop adapter"),
        ):
            with self.subTest(file=target.name):
                target.write_bytes(bytes((original[0] ^ 1,)) + original[1:])  # Same length.
                confirm = Mock(return_value="INSTALL")
                with self.assertRaisesRegex(ValueError, message):
                    self.launch(confirm=confirm)
                confirm.assert_not_called()
                self.settings.assert_not_called()
                self.assert_no_device_write()
                target.write_bytes(original)

    def test_sdk_fingerprint_mismatch_cannot_start_any_device_write(self):
        self.fingerprint.return_value = "0" * 64
        with self.assertRaisesRegex(ValueError, "Java/SDK"):
            self.launch()
        self.settings.assert_not_called()
        self.assert_no_device_write()

    def test_firmware_changed_while_user_reviews_is_rechecked_before_write(self):
        def confirm(prompt):
            original = self.firmware_bytes
            self.firmware.write_bytes(bytes((original[0] ^ 1,)) + original[1:])
            return "INSTALL"

        with self.assertRaisesRegex(ValueError, "Firmware file"):
            self.launch(confirm=confirm)
        self.assertEqual(self.fingerprint.call_count, 2)
        self.identities.assert_called_once()  # Second read is after the second file check.
        self.assert_no_device_write()

    def test_battery_drop_after_confirmation_cannot_start_sdk(self):
        fresh = copy.deepcopy(self.snapshot)
        fresh["battery_percent"] = [80, 49, None]
        self.settings.side_effect = [self.snapshot, fresh]
        with self.assertRaisesRegex(ValueError, "battery level"):
            self.launch()
        self.assertEqual(self.settings.call_count, 2)
        self.assert_no_device_write()

    def test_missing_post_update_identity_never_becomes_success(self):
        self.identities.side_effect = [identity(), identity(), TimeoutError("No post-update identity")]
        with self.assertRaises(TimeoutError):
            self.launch()
        self.sdk.assert_called_once()
        self.restore.assert_not_called()
        report = self.saved_report()
        self.assertTrue(report["sdk_lifecycle_complete"])
        self.assertFalse(report["successful"])
        self.assertIn("TimeoutError", report["error"])

    def test_wrong_post_update_profile_blocks_restore_and_success(self):
        self.identities.side_effect = [identity(), identity(), identity(V008)]
        with self.assertRaisesRegex(ValueError, "Unexpected firmware profile"):
            self.launch()
        self.sdk.assert_called_once()
        self.restore.assert_not_called()
        self.connect.assert_not_called()
        report = self.saved_report()
        self.assertFalse(report["successful"])
        self.assertEqual(report["post_profile"], V008)

    def test_unconfirmed_settings_restore_keeps_final_report_unsuccessful(self):
        self.identities.side_effect = [identity(), identity(), identity(V012)]
        self.restore.return_value = {"ok": False, "unverified": ["SN"]}
        with self.assertRaisesRegex(RuntimeError, "restoration"):
            self.launch()
        self.assertFalse(self.saved_report()["successful"])
        self.restore.assert_called_once()

    def test_verified_success_keeps_private_backup_values_out_of_technical_report(self):
        self.identities.side_effect = [identity(), identity(), identity(V012)]
        report = self.launch()
        self.assertTrue(report["successful"])
        self.assertTrue(report["sdk_lifecycle_complete"])
        self.assertEqual(report["post_profile"], V012)
        self.restore.assert_called_once()
        public = json.dumps(self.saved_report()) + "\n".join(self.logs)
        self.assertNotIn("PRIVATE_TEST_SERIAL", public)
        self.assertNotIn("PRIVATE_TEST_NAME", public)
        backup = next((self.base / "private_backups").glob("*.json")).read_text()
        self.assertIn("PRIVATE_TEST_SERIAL", backup)


class LifecycleEvidenceTests(unittest.TestCase):
    def invoke_sdk(self, names, returncode=0):
        bridge = Mock(port=12345, token="0" * 32, session_count=2, tx_bytes=10, rx_bytes=10, errors=[])
        process = Mock()
        process.stdout = io.StringIO("".join(json.dumps({"event": name, "detail": "fixture"}) + "\n" for name in names))
        process.stderr = io.StringIO("")
        process.stdin = io.StringIO()
        process.poll.return_value = returncode
        process.wait.return_value = returncode
        report = {}
        paths = {name: Path(name) for name in ("java", "sdk", "adapter", "firmware")}
        with patch.object(updater, "NativeBridge", return_value=bridge), \
             patch.object(updater.subprocess, "Popen", return_value=process):
            try:
                updater.sdk_update(MAC, paths, report, log=lambda message: None, initial_channel=3)
                failure = None
            except RuntimeError as error:
                failure = error
        bridge.close.assert_called_once()
        return report, failure

    def test_zero_exit_with_any_missing_lifecycle_event_is_not_success(self):
        for missing in LIFECYCLE:
            with self.subTest(missing=missing):
                report, failure = self.invoke_sdk([name for name in LIFECYCLE if name != missing])
                self.assertIsInstance(failure, RuntimeError)
                self.assertEqual(report["sdk_exit"], 0)
                self.assertFalse(report["sdk_lifecycle_complete"])

    def test_failure_event_or_nonzero_exit_overrides_completion_events(self):
        for names, code in (([*LIFECYCLE, "FAILED"], 0), (LIFECYCLE, 1)):
            with self.subTest(names=names, returncode=code):
                report, failure = self.invoke_sdk(names, code)
                self.assertIsInstance(failure, RuntimeError)
                self.assertFalse(report["sdk_lifecycle_complete"])

    def test_complete_zero_exit_lifecycle_is_accepted_for_later_postcheck(self):
        report, failure = self.invoke_sdk(LIFECYCLE)
        self.assertIsNone(failure)
        self.assertTrue(report["sdk_lifecycle_complete"])
        self.assertNotIn("successful", report)  # Final success belongs to run() postchecks.


if __name__ == "__main__":
    unittest.main()
