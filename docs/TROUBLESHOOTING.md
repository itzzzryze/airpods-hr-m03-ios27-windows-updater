# Troubleshooting

| Symptom | Action |
| --- | --- |
| Python not found | Install Python 3.10+ from python.org with the launcher or PATH option, then reopen the BAT file. |
| No devices listed | Pair and connect the earbuds in Windows Settings first. Make sure both are outside the case. If Windows PnP discovery fails, enter the Bluetooth Classic address manually. The list may include stale or unrelated devices; select carefully. |
| No complete firmware profile | Disconnect other devices and close companion apps. Use the read-only channel probe to inspect the advertised SDP endpoints. Do not choose a firmware from the name or chip model alone. |
| Unsupported profile | Stop. Do not bypass the profile check, even for another M03 or Airoha AB1562AE revision. |
| Preparation/download fails | Retry preparation only. Cached verified downloads are reused. The SDK conversion log is local; review and redact it before sharing anything. |
| SDK fingerprint mismatch | Do not start the updater. `runtime/sdk-check.json` records class-hash differences; review it before sharing. Do not disable the fingerprint verification. |
| Battery or settings check fails | Charge both earbuds and reconnect them. Do not fabricate missing settings or bypass the battery gate. |
| Progress reaches 100%, then restarts at 0% | Expected transition between the two transfer roles. Keep the window open until the explicit success message, including both-device restart and postchecks. |
| Write has started and then fails | Do not blindly retry, reset or start the optional patch. Keep the earbuds and PC powered and retain your private report. Review the failure stage before attempting recovery. There is no guaranteed recovery path. |
| Stock V012 succeeds but iPhone still fails | Disconnect Windows and retry pairing once. Confirm the full V012 profile. The optional community patch is a separate, experimental action. |
| Stock V012 fixes pairing | Stop. No patch needed. |

## Manual Bluetooth address (Windows PowerShell)

If the device picker cannot find the correct earbud record, this read-only command lists Classic Bluetooth device entries and their instance IDs:

```powershell
Get-PnpDevice -Class Bluetooth |
    Where-Object { $_.InstanceId -like 'BTHENUM\DEV_*' } |
    Format-Table FriendlyName, InstanceId -AutoSize
```

The twelve hexadecimal characters after `DEV_` are the address. Do not post them publicly. You can supply that value using `--mac` or the manual entry option.

## Reporting safely

Copy only the specific error stage, complete firmware profile and generic environment details into an issue. `private_backups/` contains actual settings and identifiers. `private_reports/`, channel reports and runtime logs can include raw device identifiers or paths; review and redact them manually. Do not upload complete Bluetooth packet captures or pairing keys.
