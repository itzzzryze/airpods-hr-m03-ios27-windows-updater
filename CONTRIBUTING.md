# Contributing

Start with read-only identification and the exact device profile. Changes that expand the firmware allowlist must be justified by the correct vendor image, board/revision compatibility and reproducible validation. Never weaken the checksum, battery, consent, post-restart or settings read-back gates to make an update succeed.

Run `python -m unittest discover -s tests -q` before submitting changes. Use invented device addresses and settings in all fixtures. Do not commit any downloaded SDK, APK, firmware, private backups, raw reports or packet captures. When a distribution file is changed, update the source checksum manifest and document any change to the adapter or firmware pins; the CI integrity test intentionally detects stale manifests. Stage the intended source files before running `python tools/verify_distribution.py`: the verifier requires the Git-tracked file list to match the manifest plus `SHA256SUMS.txt`. Untracked runtime files are not included.

A useful compatibility report includes the full profile, firmware action, device family, Windows version, Bluetooth adapter and iOS version, plus whether both earbuds play audio and reconnect. Do not imply support based on a seller name or chip alone. Distinguish hardware observations from simulation results.

## Publishing a prerelease

Update `release.json`, `docs/RELEASE_NOTES.md`, the changelog and source checksums together. A change to `release.json` on `main` triggers the release workflow, which repeats the Windows/Linux test matrix before publishing a source ZIP and its checksum. Maintainers can also run it manually from Actions. Existing releases are never overwritten; publish a new version for changed release contents. The publishing job alone receives repository contents-write permission.
