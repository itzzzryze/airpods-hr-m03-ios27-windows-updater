# Validation and compatibility evidence

## Observed hardware result (v0.1.1, 2026-12-01)

One user-owned HR M03-ST earbud pair was identified by a complete device-reported profile, not its advertised name:

| Before | After |
| --- | --- |
| `A5G_BY_G23_M03_ST_008_20250331_L` | `A5G_BY_G23_M03_ST_012_20250707_L` |
| iPhone on iOS 27 could not complete Bluetooth pairing | User reported successful iPhone connection and functioning earbuds |
| No community patch installed | Stock V012 only |

The Windows updater reported both transfer roles at 100%, confirmed the final SDK restart and both-device status, re-read the expected profile and verified saved settings. The user then reported that pairing and operation worked. The optional patch was not run. No raw device logs, MAC addresses, names, serial numbers or personal paths are published.

This is one reported end-to-end hardware result, not a population-wide compatibility guarantee. The root cause of this individual failure was not independently isolated to a particular firmware instruction. The fact that the stock update worked does not prove that the community patch is unnecessary for all other devices.

## v0.2.0 public refactor

The public package changes device selection, language, documentation and local file names. The original operational Java adapter class bytes and the pinned SDK/firmware inputs are unchanged. Five Java test-only class files were removed from the shipped adapter JAR; their source remains with invented fixture addresses. The JAR checksum was updated. The exact profile and battery allowlists, consent gates, lifecycle checks and settings-restore verification remain intact.

The offline suite contains 76 Python unit/regression tests: the previous 62 tests, seven tests for device selection and seven tests for the publication inventory. The inventory tests use temporary Git repositories to check that additional tracked files are rejected while untracked runtime files remain local. The suite passes locally. Public [GitHub Actions runs](https://github.com/itzzzryze/airpods-hr-m03-ios27-windows-updater/actions/workflows/ci.yml) report the Windows and Linux results for Python 3.10 and 3.13. The release workflow repeats this complete matrix and publishes only after all four jobs pass.

The first public run exposed a Windows short-path issue in the new temporary Git test fixtures. The fixtures now resolve their paths before verification, matching the production verifier. No firmware checks were weakened to resolve that test failure.

The new Windows device picker and revised public package have not been physically run on the original earbuds. The optional community patch has not been physically tested through the Windows port.

## Earlier simulated evidence

The private v0.1.1 build had eight original-engine integration cases passing against a simulated device, including both exact images, low batteries, missing partner, integrity failure, disconnection and cancellation. The historical [simulator matrix](historical_simulator_matrix.json) and [test summary](historical_test_summary.json) are retained for transparency; they refer to the earlier pre-hardware-test package and not fresh hardware tests of the public release. The original simulation harness is not bundled here, so these historical results are not independently reproducible from this repository alone. The included Python unit tests are reproducible locally.

## Unsupported profiles

The upstream M03 Android APK also accepts `A5G_BY_G23_M03_ST_005_20241224_L`; this Windows port intentionally does **not** widen its stock upgrade gate to that or other revisions without equivalent verification. The HR+ upstream patch targets a different M05 profile. Report additional hardware results rather than forcing cross-flashes.
