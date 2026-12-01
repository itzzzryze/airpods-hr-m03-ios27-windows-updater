# HR M03 iOS 27 Fix for Windows

**Native Windows firmware updater for HR M03-ST / Airoha AB1562AE earbuds with iOS 27 Bluetooth pairing issues. No Android phone, emulator or Mac required.**

[![Offline tests](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/actions/workflows/ci.yml/badge.svg)](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/actions/workflows/ci.yml) ![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4) ![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB) ![Status: experimental](https://img.shields.io/badge/status-experimental-E6A23C) ![License: MIT for glue code](https://img.shields.io/badge/glue%20code-MIT-555555)

[Releases](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/releases) · [Download source ZIP](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/archive/refs/heads/main.zip) · [Compatibility](#compatibility) · [Quick start](#quick-start) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [Validation](docs/VALIDATION.md)

> [!IMPORTANT]
> **Try stock V012 first.** On one physically tested HR M03-ST V008 pair, the unmodified V012 firmware restored iPhone pairing on iOS 27. The community patch was not needed. If your earbuds work after the stock update, stop there.
>
> This is an independent, experimental project for specifically identified third-party earbuds. Flashing firmware can permanently brick them. It is not an Apple, Airoha, HR or BullSuper release. It does not update genuine Apple AirPods.

## What problem does this solve?

Some HR / AirReps V5.3 AirPods Pro 2 replicas with older M03-ST firmware can connect to Windows, an iPad or another phone but fail to pair with an iPhone running iOS 27. The iPhone may show **Connection Failed**, spin indefinitely or recognize the earbuds without completing pairing. This project grew out of one such case that was resolved by updating to unmodified stock V012 from Windows.

The updater identifies the exact earbud firmware, connects directly over native Windows Bluetooth Classic (RFCOMM), and uses a locally prepared Airoha firmware-over-the-air (FOTA) engine to install the appropriate image. The stock update is the preferred first step for the supported V008 profile. An independently developed community patch is available as an optional second step.

## Compatibility

**Check the full firmware profile, not the Bluetooth name, chip name, seller label or short firmware version.** Airoha AB1562AE alone does not establish compatibility.

| Current profile | Supported action | Evidence |
| --- | --- | --- |
| `A5G_BY_G23_M03_ST_008_20250331_L` | Stock V012 upgrade | One reported physical Windows update and successful iOS 27 pairing using the earlier v0.1.1 tool |
| `A5G_BY_G23_M03_ST_012_20250707_L` | Optional community iOS 27 patch **only if still needed** | Original community patch has one reported Android-based test, starting from V005; Windows patch path simulated, not physically tested here |
| Other HR / M03 firmware (including V005), HR+ / M05, TigerBuilder, Huilian, other Airoha models, genuine AirPods | **No firmware write support** | Read-only identification may work; compatibility is not established |

The public v0.2.0 refactor retains the tested firmware images and update engine, but adds a new Windows device-selection interface. This revised package has offline regression tests; its live Windows selection and firmware update have not been retested on hardware. See [Validation](docs/VALIDATION.md).

## Quick start

### Requirements

- Windows x64 with a working Bluetooth Classic adapter and native Windows Bluetooth stack.
- [Python 3.10 or later](https://www.python.org/downloads/windows/) (enable the Python launcher or add Python to PATH). No pip dependencies or administrator access are normally required.
- Internet access for the pinned downloads during preparation (about 80 MiB); at least 500 MB free disk space.
- Both earbuds charged to at least 50%, outside the case; fully charging them is recommended. Pair the earbuds with Windows and disconnect them from other phones, tablets and computers.

### 1. Identify your earbuds (read-only)

Download an updater ZIP from [Releases](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/releases), or use **Code → Download ZIP** for the current source, then fully extract it to a new folder. Double-click `STATUS.bat`, choose your device from the Windows Bluetooth records, and read the complete firmware profile. You can also enter its Bluetooth address manually. The name is only a selection aid; firmware validation is independent.

**If the reported profile does not match the compatibility table, stop. Do not rename a firmware file or modify an allowlist to force an update.**

### 2. Prepare the local runtime (no firmware writes)

Double-click `00_PREPARE.bat`. It retrieves pinned versions of the upstream APK, dex2jar, a local Windows Java runtime and stock firmware. It prepares the existing Airoha update engine locally and verifies the downloads, converted SDK classes and both firmware images using fixed sizes and SHA-256 checksums. No Bluetooth connection is opened during preparation. The system Java installation is not changed.

The conversion can take several minutes. Keep the extracted folder in the same location once preparation succeeds. Downloads are reused when their checksums match.

### 3. Install stock V012 (for the exact V008 profile)

1. Keep both charged earbuds out of the case and close other earbud management apps. Stop music playback. Keep your PC awake and run only one updater at a time.
2. Double-click `01_STOCK_V012.bat` and select the correct device. Review the exact source profile, target, firmware hash and battery levels. The program saves existing device settings privately before asking for confirmation.
3. Type `INSTALL` only when you accept the risk and the displayed details are correct. Do not interrupt power, Bluetooth or the process. Two transfer roles will run, each from 0 to 100%; the second role is expected.
4. **Do not stop at 100%.** Wait for the final `SUCCESS: update lifecycle, restart, firmware profile and saved settings confirmed.` message. The updater checks both earbuds after restart and verifies the new HR profile and restored settings.
5. Close the finished updater, disconnect the earbuds from Windows (do not delete the Windows pairing unnecessarily), and pair them with the iPhone. Test audio in both earbuds and reconnect once.

**If iPhone pairing works, you are done. Do not install the optional patch just because it is available.**

### 4. Optional: install the community iOS 27 patch

Only consider `02_OPTIONAL_IOS27_PATCH.bat` if your earbuds still cannot pair after a successful stock V012 update, or if you already have the exact supported V012 profile and still experience the issue. Reconnect them to Windows, confirm the exact V012 profile and follow the same battery, confirmation and restart checks. This path remains experimental on Windows. The displayed version stays V012; the version number alone cannot prove the patch is present. A later stock update may overwrite the patch.

## Command-line usage

All BAT launchers accept the same optional explicit device address as the Python CLI (except preparation). The example below uses an invented locally administered address; substitute your own. The program never selects an earbud automatically.

```powershell
py -3 -X utf8 updater.py status
py -3 -X utf8 prepare_runtime.py
py -3 -X utf8 updater.py official --mac 02:00:00:00:00:01
# Only if stock V012 did not solve pairing:
py -3 -X utf8 updater.py patch --mac 02:00:00:00:00:01
```

For detailed read-only SDP/RFCOMM diagnostics, use `py -3 -X utf8 channel_probe.py`. The probe does not scan arbitrary channels or flash firmware; it queries advertised SPP endpoints. Its local report can contain Bluetooth addresses and service names.

## How it works

```mermaid
flowchart TD
  A[Select a Bluetooth Classic device] --> B[Discover advertised RFCOMM services]
  B --> C[Read exact HR firmware profile]
  C --> D{Supported V008?}
  D -->|Yes| E[Verify files, battery, settings and consent]
  E --> F[Stock V012 via local Airoha FOTA engine]
  F --> G[Verify both restarts, profile and settings]
  G --> H[Test iPhone pairing]
  D -->|Already exact V012| H
  D -->|Other profile| X[Stop: no firmware writes]
  H -->|Works| I[Done]
  H -->|Still fails| J[Optional V012 community patch]
```

The Python transport uses Windows Winsock RFCOMM with authentication and encryption. An independent Java adapter bridges the locally prepared original update engine to the Windows connection over loopback. The updater resolves SDP channels instead of assuming a fixed Bluetooth channel. See [Architecture and safeguards](docs/ARCHITECTURE.md) for the details.

## Safety, privacy and limitations

- Exact profile allowlists, pinned file hashes, full settings backup and a fresh battery/profile check before write operations. No arbitrary firmware input or compatibility override is exposed by the launcher.
- Both transfers, commit, restart, new profile and read-back of saved settings are required before success. A completed transfer is not the same as a successful update.
- The settings backup is **not a firmware backup**. There is no guaranteed rollback or recovery if a flash fails. Do not automatically retry after an interrupted or failed write. See [Troubleshooting](docs/TROUBLESHOOTING.md).
- `private_backups/`, `private_reports/`, `runtime/`, `firmware/` and the channel report are ignored by Git. Backups and raw reports can contain names, serial numbers, Bluetooth addresses, paths or other identifiers. Keep them local; never upload them unredacted. There is no telemetry or automatic report upload.
- The preparation step fetches third-party files from GitHub and the documented vendor HTTP endpoint. The stock file is pinned to a known SHA-256, not verified by a manufacturer digital signature. Hashes establish exact bytes, not universal hardware compatibility or vendor authenticity.

## Development and reporting

```bash
python -m unittest discover -s tests -q
python tools/verify_distribution.py
```

The included Python tests are offline and do not touch real Bluetooth hardware. GitHub Actions is configured for Windows and Linux with Python 3.10 and 3.13. The distribution verifier checks file hashes, the exact adapter contents and, in a Git checkout, the complete tracked file list so an extra tracked backup or report cannot silently pass. Actual Windows hardware validation is separate. See [Contributing](CONTRIBUTING.md) and [Validation](docs/VALIDATION.md).

When reporting a success or failure, include the full firmware profile, Windows version, Bluetooth adapter, iOS version, action and exact failure stage. Do not post personal Bluetooth addresses, names, serials, keys or unredacted logs. Use the issue forms.

## Credits and licensing

- [NoRiCKaB3/hr-m03-st-ios27-patch](https://github.com/NoRiCKaB3/hr-m03-st-ios27-patch) — M03 compatibility research, upstream APK and optional patched V012 image.
- [Niaktou/hrplus-ios27-patch](https://github.com/Niaktou/hrplus-ios27-patch) — original HR+ negotiation patch research. The M05 image is **not** used by this project.
- [dex2jar](https://github.com/pxb1988/dex2jar) and [Eclipse Temurin](https://adoptium.net/) — pinned local runtime tooling.

MIT applies only to the independently authored Python/Java glue code and project documentation. Proprietary firmware, the APK and vendor SDK classes are **not distributed in this repository** and remain subject to their own rights and terms. See [Third-party notices](THIRD_PARTY_NOTICES.md). Apple, AirPods and iOS are trademarks of their respective owner; this project is not affiliated with Apple.
