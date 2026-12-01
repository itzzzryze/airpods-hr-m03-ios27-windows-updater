## HR M03 iOS 27 Fix for Windows — v0.2.0

An English, native Windows updater for the exact HR M03-ST firmware profiles listed below. No Android phone, emulator or Mac is required.

**Stock V012 first.** One pair starting on `A5G_BY_G23_M03_ST_008_20250331_L` completed the stock update using the earlier v0.1.1 tool, then connected successfully to an iPhone on iOS 27. The community patch was not installed. If stock V012 fixes pairing, stop there.

### Download and start

1. Download `hr-m03-ios27-windows-updater-v0.2.0.zip` from this release and extract it completely.
2. Use Windows x64 with Python 3.10+ and a Bluetooth Classic adapter.
3. Run `STATUS.bat` to explicitly select a device and identify its full firmware profile.
4. For the exact supported V008 profile, run `00_PREPARE.bat`, then follow the README before running `01_STOCK_V012.bat`.
5. Test iPhone pairing after the updater confirms the final restart, profile and settings checks.

The ZIP contains source, documentation and the project's small Java adapter. Firmware, APK and vendor SDK classes are downloaded and prepared locally with pinned hashes; they are not bundled in the ZIP. A separate SHA-256 file is attached for the download.

### Compatibility and validation

- Stock V012 upgrade: only `A5G_BY_G23_M03_ST_008_20250331_L`.
- Optional community patch: only `A5G_BY_G23_M03_ST_012_20250707_L`, and only if pairing still fails. Its displayed version remains V012.
- Other revisions, V005, M05/HR+, other boards and genuine Apple AirPods are unsupported.
- This prerelease is published only after the offline suite and distribution integrity checks pass on Windows and Linux with Python 3.10 and 3.13.
- All 13 shipped operational Java classes are byte-identical to the earlier successful v0.1.1 build. The new Windows device picker and public refactor have not been retested on physical earbuds. The optional Windows patch has no physical test result here.

Firmware flashing can permanently damage incompatible or interrupted devices. Exact profile checks, battery checks, settings backups and restart verification reduce avoidable errors; they do not guarantee recovery. Settings backups are not firmware backups. Keep private backups and raw reports local.

See the README, `docs/VALIDATION.md`, `docs/TROUBLESHOOTING.md` and `THIRD_PARTY_NOTICES.md` in the archive for the complete instructions, evidence and upstream credits.
