"""Preparation regressions: no Bluetooth, downloads, SDK or firmware writes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import prepare_runtime as prep


class PreparationTests(unittest.TestCase):
    def test_converter_pins_identity_hash_mode_and_explicit_sorted_jars(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "lib").mkdir()
            for name in ("z.jar", "a.jar", "notes.txt"):
                (root / "lib" / name).write_bytes(b"fixture")
            command = prep.converter_command("java.exe", root, root / "out.jar", root / "full APK.apk")
            self.assertLess(command.index("-XX:+UnlockExperimentalVMOptions"), command.index("-XX:hashCode=2"))
            self.assertEqual(command[command.index("-cp") + 1], os.pathsep.join(
                str(root / "lib" / name) for name in ("a.jar", "z.jar")))
            self.assertNotIn("*", command[command.index("-cp") + 1])
            self.assertEqual(command[-1], str(root / "full APK.apk"))

    def test_java_option_environment_is_isolated_without_changing_parent(self):
        original = {"JAVA_TOOL_OPTIONS": "private-agent-value", "jdk_java_options": "private-value",
                    "_JAVA_OPTIONS": "private-value", "PATH": "keep", "TEMP": "keep-too"}
        copied = dict(original)
        self.assertEqual(prep.converter_environment(original), {"PATH": "keep", "TEMP": "keep-too"})
        self.assertEqual(original, copied)

    def test_converter_child_cannot_inherit_overriding_java_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code = "import json,os; print(json.dumps({k:k in os.environ for k in ['JAVA_TOOL_OPTIONS','JDK_JAVA_OPTIONS','_JAVA_OPTIONS']}))"
            with patch.dict(os.environ, {key: "private-value" for key in prep.CONVERTER_ENV_OPTIONS}):
                prep.run_converter([sys.executable, "-c", code], root, log=lambda _: None)
            result = json.loads((root / "conversion.log").read_text())
            self.assertEqual(result, {key: False for key in prep.CONVERTER_ENV_OPTIONS})

    def test_converter_error_cannot_be_accepted_or_retried_with_weaker_flags(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(RuntimeError):
            prep.run_converter([sys.executable, "-c", "raise SystemExit(7)"], Path(directory), log=lambda _: None)

    def test_converter_timeout_reaps_its_child(self):
        created = []
        real_popen = subprocess.Popen

        def capture(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            created.append(child)
            return child

        with tempfile.TemporaryDirectory() as directory, patch.object(prep.subprocess, "Popen", capture):
            with self.assertRaises(TimeoutError):
                prep.run_converter([sys.executable, "-c", "import time; time.sleep(10)"],
                                   Path(directory), log=lambda _: None, timeout=0.1)
        self.assertEqual(len(created), 1)
        self.assertIsNotNone(created[0].poll())


if __name__ == "__main__":
    unittest.main()
