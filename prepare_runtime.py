"""Prepare private, pinned runtime dependencies without installing system software.

Vendor SDK classes and firmware are obtained from their published downloads on
the user's machine. This source package does not redistribute those binaries.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from sdk_fingerprint import sdk_fingerprint, SDK_CLASS_COUNT
from sdk_diagnostics import write_sdk_diagnostic

DOWNLOADS = {
    "apk": {
        "file": "HR-M03-iOS27-patch.apk",
        "url": "https://github.com/NoRiCKaB3/hr-m03-st-ios27-patch/releases/download/v0.1.0/HR-M03-iOS27-patch.apk",
        "size": 14889768,
        "sha256": "a884e573ee15c407c99f5792c12d32e1d8553c4674a75f8bd610d91da2190861",
    },
    "dex_tools": {
        "file": "dex-tools-v2.4.zip",
        "url": "https://github.com/pxb1988/dex2jar/releases/download/v2.4/dex-tools-v2.4.zip",
        "size": 19105975,
        "sha256": "ee7c45eb3c1d2474a6145d8d447e651a736a22d9664b6d3d3be5a5a817dda23a",
    },
    "java": {
        "file": "OpenJDK21U-jre_x64_windows_hotspot_21.0.13.1_2.zip",
        "url": "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jre_x64_windows_hotspot_21.0.13.1_2.zip",
        "size": 49108427,
        "sha256": "e15ee1e54a5a3b38027a09cedfa87bc3348d7dd3ce50866dd3d9671d7fffc6c1",
    },
    "stock": {
        "file": "M03_ST_V012_official.bin",
        "url": "http://43.138.251.38/profile/upload/2025/07/07/A5G_BY_G23_M03_ST_012_20250707_L_FotaPackage_20250707182713A024.bin",
        "size": 1055094,
        "sha256": "c90ace5e4c4b3e56c55b87bc21e0f7b1a2f491d0ab7fe0f2295701452f1ff44f",
    },
}
PATCH_SHA = "a6c5fab0d7cadf63cd9b78528a3b016ce3c90fc79caf044ef3d28d21e9eb0508"
PATCH_SIZE = 1054532
SDK_AGGREGATE = "f0cbcbd261740f86e6840dbba6cf83272a60ec1a9b47b802bcb2dfd9da6d2008"
CONVERTER_OPTIONS = ("-XX:+UnlockExperimentalVMOptions", "-XX:hashCode=2",
                     "-Xms128m", "-Xmx1536m")
CONVERTER_ENV_OPTIONS = {"JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"}


def converter_command(java, dex_dir, output, apk):
    """Use a fixed identity-hash strategy only while translating the APK.

    dex2jar's IR optimizer uses identity-keyed sets. HotSpot mode 2 returns
    identity hash 1 for every object, removing JVM/startup hash-seed variation.
    The firmware engine itself is never launched with these converter options.
    """
    jars = sorted((Path(dex_dir) / "lib").glob("*.jar"), key=lambda p: p.name)
    if not jars:
        raise ValueError("Converter libraries are missing")
    return [str(java), *CONVERTER_OPTIONS, "-cp", os.pathsep.join(map(str, jars)),
            "com.googlecode.dex2jar.tools.Dex2jarCmd", "-f", "-o", str(output), str(apk)]


def converter_environment(source=None):
    """Keep caller environment unchanged; isolate only this Java child."""
    source = os.environ if source is None else source
    return {key: value for key, value in source.items() if key.upper() not in CONVERTER_ENV_OPTIONS}


def run_converter(command, runtime, log=print, *, timeout=600):
    started = time.monotonic()
    with (Path(runtime) / "conversion.log").open("w", encoding="utf-8") as out:
        process = subprocess.Popen(command, cwd=runtime, stdout=out,
                                   stderr=subprocess.STDOUT, env=converter_environment())
        try:
            while True:
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError("SDK conversion timed out; see runtime/conversion.log")
                try:
                    code = process.wait(timeout=min(15, remaining))
                    if code:
                        raise RuntimeError("SDK conversion failed; see runtime/conversion.log")
                    return
                except subprocess.TimeoutExpired:
                    log("  SDK conversion in progress: %d seconds ..." % (time.monotonic() - started))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(spec, directory, log=print):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / spec["file"]
    if target.is_file() and target.stat().st_size == spec["size"] and sha256(target) == spec["sha256"]:
        log("Already verified: " + target.name)
        return target
    partial = target.with_name(target.name + ".part")
    request = urllib.request.Request(spec["url"], headers={"User-Agent": "HR-Windows-Port/0.1"})
    digest = hashlib.sha256()
    total = 0
    next_progress = 5 * 1024 * 1024
    log("Downloading " + target.name)
    try:
        with urllib.request.urlopen(request, timeout=30) as response, partial.open("wb") as out:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > spec["size"]:
                    raise ValueError("Download is larger than the pinned file")
                out.write(chunk)
                digest.update(chunk)
                if total >= next_progress:
                    log("  %.1f / %.1f MiB" % (total / 1048576, spec["size"] / 1048576))
                    next_progress += 5 * 1024 * 1024
        if total != spec["size"] or digest.hexdigest() != spec["sha256"]:
            raise ValueError("Size or SHA-256 mismatch: " + target.name)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def extract_verified_zip(archive, directory, *, archive_root=None, required=()):
    """Replace an installation with a fresh extraction of a hash-checked ZIP.

    Never merge with cached executable files. Extraction and CRC checks finish
    before the previous directory is moved; a failed promotion restores it.
    """
    directory = Path(os.path.abspath(directory))
    for path in (directory, *directory.parents):
        try:
            details = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode) or getattr(details, "st_file_attributes", 0) & 0x400:
            raise ValueError("Runtime path must not contain symlinks or reparse points")
    directory.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="." + directory.name + "-prepare-", dir=directory.parent))
    preserve_staging = False
    try:
        extracted = staging / "extracted"
        extracted.mkdir()
        with zipfile.ZipFile(archive) as source:
            entries, seen, total = [], set(), 0
            reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            reserved |= {kind + digit for kind in ("COM", "LPT") for digit in "123456789¹²³"}
            for member in source.infolist():
                name = member.filename
                parts = (name[:-1] if member.is_dir() else name).split("/")
                if (name != member.orig_filename or "\\" in name or ":" in name or
                        any(part in ("", ".", "..") or part.endswith((".", " ")) or
                            part.split(".", 1)[0].upper() in reserved or
                            any(ord(c) < 32 or c in '<>"|?*' for c in part) for part in parts)):
                    raise ValueError("Unexpected archive path")
                key = "/".join(parts).casefold()
                mode = stat.S_IFMT(member.external_attr >> 16)
                if (key in seen or mode not in (0, stat.S_IFREG, stat.S_IFDIR) or
                        member.external_attr & 0x400 or
                        (archive_root is not None and parts[0] != archive_root)):
                    raise ValueError("Unexpected or linked archive entry")
                seen.add(key)
                total += member.file_size
                if member.file_size > 512 * 1024 * 1024 or total > 1024 * 1024 * 1024:
                    raise ValueError("Unexpected archive size")
                entries.append((member, extracted.joinpath(*parts)))
            for member, destination in entries:
                if member.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with source.open(member) as incoming, destination.open("xb") as output:
                        shutil.copyfileobj(incoming, output, length=1024 * 1024)
        payload = extracted / archive_root if archive_root is not None else extracted
        if not payload.is_dir() or any(not (payload / item).is_file() for item in required):
            raise ValueError("Unexpected runtime directory structure")
        previous = staging / "previous"
        if directory.exists():
            directory.rename(previous)
        try:
            payload.rename(directory)
        except BaseException:
            if previous.exists():
                try:
                    previous.rename(directory)
                except OSError:
                    preserve_staging = True  # Retain the previous tree if rollback is blocked.
            raise
    finally:
        if not preserve_staging:
            shutil.rmtree(staging, ignore_errors=True)


def prepare(base, *, java_override=None, log=print):
    base = Path(base).resolve()
    cache = base / "runtime" / "downloads"
    runtime = base / "runtime"
    firmware = base / "firmware"
    cache.mkdir(parents=True, exist_ok=True)
    firmware.mkdir(exist_ok=True)
    apk = download(DOWNLOADS["apk"], cache, log)
    dex = download(DOWNLOADS["dex_tools"], cache, log)
    if java_override:
        java = Path(java_override).resolve()
        if not java.is_file():
            raise ValueError("Java path does not exist")
    else:
        if os.name != "nt":
            raise OSError("Preparation targets Windows; development tests require --java.")
        java_zip = download(DOWNLOADS["java"], cache, log)
        java = runtime / "java" / "jdk-21.0.13.1+2-jre" / "bin" / "java.exe"
        extract_verified_zip(java_zip, runtime / "java",
                             required=("jdk-21.0.13.1+2-jre/bin/java.exe",))
        if not java.is_file():
            raise ValueError("Unexpected Java directory structure")
    dex_dir = runtime / "dex-tools-v2.4"
    extract_verified_zip(dex, dex_dir, archive_root="dex-tools-v2.4",
                         required=("lib/dex-tools-v2.4.jar",))
    sdk = runtime / "m03-sdk.jar"
    valid_sdk = False
    if sdk.is_file():
        try:
            valid_sdk = sdk_fingerprint(sdk) == SDK_AGGREGATE
        except (OSError, ValueError, zipfile.BadZipFile):
            pass
    if not valid_sdk:
        log("Preparing the original Airoha Java engine reproducibly (may take several minutes) ...")
        full = runtime / "converted-full.jar"
        command = converter_command(java, dex_dir, full, apk)
        run_converter(command, runtime, log)
        temporary = sdk.with_suffix(".tmp")
        with zipfile.ZipFile(full) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as out:
            for name in sorted(source.namelist()):
                if name.startswith("com/airoha/") and name.endswith(".class"):
                    entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    out.writestr(entry, source.read(name))
        try:
            matches = sdk_fingerprint(temporary) == SDK_AGGREGATE
        except (OSError, ValueError, zipfile.BadZipFile):
            matches = False
        if not matches:
            try:
                write_sdk_diagnostic(runtime, base / "sdk_reference.json", SDK_AGGREGATE,
                                     temporary, reason="fingerprint_mismatch",
                                     fixed_options=CONVERTER_OPTIONS)
            except Exception:
                log("Could not write SDK mismatch report; retain runtime/m03-sdk.tmp locally.")
            raise ValueError("SDK classes differ from the verified build. Review runtime/sdk-check.json before sharing it; do not start an update.")
        temporary.replace(sdk)
        full.unlink()
    stock = download(DOWNLOADS["stock"], firmware, log)
    patch = firmware / "M03_ST_V012_iOS27.bin"
    with zipfile.ZipFile(apk) as source:
        left, right = source.read("assets/hrpatch/left.bin"), source.read("assets/hrpatch/right.bin")
    if left != right or len(left) != PATCH_SIZE or hashlib.sha256(left).hexdigest() != PATCH_SHA:
        raise ValueError("Bundled M03 patch files do not match the published checksums")
    patch.write_bytes(left)
    info = {"java": str(java), "sdk": str(sdk), "sdk_class_fingerprint": SDK_AGGREGATE,
            "official": str(stock), "patch": str(patch), "source_apk_sha256": DOWNLOADS["apk"]["sha256"]}
    (runtime / "paths.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    log("Runtime and both firmware files prepared and verified against pinned checksums.")
    return info


def main():
    parser = argparse.ArgumentParser(description="Prepare the local runtime for the HR Windows updater")
    parser.add_argument("--java", help=argparse.SUPPRESS)
    parser.add_argument("--base", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    try:
        print("Preparation v0.2.0 - reproducible SDK conversion", flush=True)
        prepare(args.base, java_override=args.java, log=lambda message: print(message, flush=True))
    except KeyboardInterrupt:
        print("Preparation cancelled; no Bluetooth connection or firmware installation started.")
        return 1
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print("Preparation stopped: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
