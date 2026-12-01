"""Check the exact public source distribution and the packaged glue-only JAR."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "SHA256SUMS.txt"


def _verify_tracked_files(paths):
    """Check the publication inventory without inspecting untracked device data."""
    if not (ROOT / ".git").exists():
        return  # Extracted release archives do not require Git.
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
            check=True, timeout=15,
        )
    except FileNotFoundError as exc:
        raise ValueError("Git is required to verify a Git checkout; install Git or use an extracted release ZIP") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Timed out while reading Git-tracked files") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Git file inventory failed (exit {exc.returncode}); check the checkout and Git permissions") from exc
    except OSError as exc:
        raise ValueError(f"Could not inspect Git-tracked files ({type(exc).__name__})") from exc
    try:
        tracked = {name.decode("utf-8") for name in result.stdout.split(b"\0") if name}
    except UnicodeDecodeError as exc:
        raise ValueError("Git-tracked filenames must be valid UTF-8") from exc
    expected = set(paths) | {"SHA256SUMS.txt"}
    unexpected = sorted(tracked - expected)
    missing = sorted(expected - tracked)
    if unexpected or missing:
        raise ValueError(
            f"Git-tracked file set differs from the distribution manifest: "
            f"unlisted tracked files={unexpected!r}; required files not tracked={missing!r}"
        )


def verify():
    paths = []
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        expected, sep, rel = line.partition("  ")
        path = ROOT / rel
        if (not sep or not re.fullmatch(r"[0-9a-f]{64}", expected) or not rel or
                Path(rel).is_absolute() or ".." in Path(rel).parts or "\\" in rel or
                not path.is_file() or path.is_symlink() or ROOT not in path.resolve().parents or rel in paths):
            raise ValueError(f"Invalid or missing manifest entry: {rel!r}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {rel}")
        paths.append(rel)
    if not paths:
        raise ValueError("Empty source manifest")
    _verify_tracked_files(paths)
    release = json.loads((ROOT / "release.json").read_text(encoding="utf-8"))
    jar = ROOT / "adapter.jar"
    if hashlib.sha256(jar.read_bytes()).hexdigest() != release["adapter_sha256"]:
        raise ValueError("Adapter hash mismatch")
    with zipfile.ZipFile(jar) as archive:
        names = archive.namelist()
        if len(names) != release["adapter_class_count"] or len(set(names)) != len(names):
            raise ValueError("Unexpected adapter class count")
        allowed = {"android/content/Context.class", "android/os/Handler.class",
                   "android/os/Looper.class", "android/os/SystemClock.class",
                   "android/util/Log.class", "com/airoha/liblinker/AirohaLinker.class",
                   "com/airoha/liblinker/host/GeneralHost.class", "com/airoha/liblogger/AirohaLogger.class",
                   "hr/bridge/Events.class", "hr/bridge/RunFotaMain.class",
                   "hr/bridge/RunFotaMain$1.class", "hr/bridge/RunFotaMain$2.class",
                   "hr/bridge/RunFotaMain$3.class"}
        if set(names) != allowed or archive.testzip() is not None:
            raise ValueError("Unexpected or corrupt adapter contents")
    print(f"Verified {len(paths)} source files and {len(names)} glue-only adapter classes.")
    return paths


if __name__ == "__main__":
    try:
        verify()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
