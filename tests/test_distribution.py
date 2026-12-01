"""Publication inventory regressions using real, temporary Git repositories."""

from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import verify_distribution as distribution


HAS_GIT = shutil.which("git") is not None


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "source"
        self.root.mkdir()
        # Match the production root, including Windows short-path expansion.
        self.root = self.root.resolve()
        for name in ("adapter.jar", "release.json"):
            shutil.copyfile(distribution.ROOT / name, self.root / name)
        (self.root / "README.txt").write_text("Public distribution fixture.\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("runtime/\nprivate_backups/\n", encoding="utf-8")
        self.paths = sorted(path.name for path in self.root.iterdir())
        (self.root / "SHA256SUMS.txt").write_text("".join(
            f"{hashlib.sha256((self.root / name).read_bytes()).hexdigest()}  {name}\n"
            for name in self.paths
        ), encoding="utf-8")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                              check=True, timeout=15)

    def initialize_git(self, *, separate=False):
        args = ["init", "--quiet"]
        if separate:
            args.extend(["--separate-git-dir", str(self.root.parent / "git-data")])
        self.git(*args)
        self.git("config", "core.autocrlf", "false")
        self.git("add", "--", *self.paths, "SHA256SUMS.txt")

    def verify(self):
        with patch.object(distribution, "ROOT", self.root), \
                patch.object(distribution, "MANIFEST", self.root / "SHA256SUMS.txt"), \
                redirect_stdout(io.StringIO()):
            return distribution.verify()

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_exact_tracked_distribution_passes(self):
        self.initialize_git()
        self.assertEqual(self.verify(), self.paths)

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_added_tracked_private_fixture_is_rejected(self):
        self.initialize_git()
        private = self.root / "private_backups" / "example.json"
        private.parent.mkdir()
        private.write_text('{"fixture": true}\n', encoding="utf-8")
        self.git("add", "--force", "--", "private_backups/example.json")
        with self.assertRaisesRegex(ValueError, "unlisted tracked files=.*private_backups/example.json"):
            self.verify()

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_manifested_file_must_be_tracked(self):
        self.initialize_git()
        self.git("rm", "--cached", "--", "README.txt")
        self.assertTrue((self.root / "README.txt").is_file())
        with self.assertRaisesRegex(ValueError, "required files not tracked=.*README.txt"):
            self.verify()

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_ignored_untracked_runtime_and_backups_do_not_block_verification(self):
        self.initialize_git()
        for directory in ("runtime", "private_backups"):
            path = self.root / directory
            path.mkdir()
            (path / "example.json").write_text('{"fixture": true}\n', encoding="utf-8")
        self.assertEqual(self.verify(), self.paths)

    def test_extracted_archive_does_not_require_git(self):
        self.assertFalse((self.root / ".git").exists())
        with patch.object(distribution.subprocess, "run", side_effect=AssertionError("Git must not run")):
            self.assertEqual(self.verify(), self.paths)

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_git_metadata_file_is_checked(self):
        self.initialize_git(separate=True)
        self.assertTrue((self.root / ".git").is_file())
        self.assertEqual(self.verify(), self.paths)
        self.git("rm", "--cached", "--", "SHA256SUMS.txt")
        with self.assertRaisesRegex(ValueError, "required files not tracked=.*SHA256SUMS.txt"):
            self.verify()

    @unittest.skipUnless(HAS_GIT, "Git is required for repository inventory tests")
    def test_invalid_git_metadata_has_an_actionable_error(self):
        (self.root / ".git").write_text("gitdir: missing-git-directory\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Git file inventory failed .*check the checkout"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
