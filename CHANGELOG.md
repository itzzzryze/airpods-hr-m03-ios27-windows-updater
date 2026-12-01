# Changelog

## v0.2.0 — initial public-ready release

- English interface, documentation and launchers.
- Explicit Windows Bluetooth device selection, with manual address fallback; no personal target or default device.
- Stock V008 → V012 update documented as the primary remedy after one reported successful physical update and iOS 27 pairing.
- Optional M03 V012 community patch retained; not automatically run.
- Exact firmware compatibility gates, pinned hashes, battery checks and post-restart verification retained.
- Private runtime reports, downloads and backups excluded from Git; sanitized Java/Python test fixtures.
- Offline tests, CI configuration, troubleshooting and third-party notices.
- Distribution verification rejects extra Git-tracked files, with regression cases for accidental backup inclusion.

The public refactor has not been retested on physical hardware. See [validation](docs/VALIDATION.md).
