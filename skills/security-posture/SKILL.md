---
name: security-posture
description: Check an Android phone's security and anti-theft setup over ADB - encryption, bootloader, patch age, screen lock, Theft Detection Lock, Remote Lock, Find Hub, Cerberus / Lock Screen Protector, screen timeout, stay-awake, lock-screen notifications, apps with accessibility / install-unknown-apps / device-admin access, debugging, location - then let the user choose fixes in a feedback form (Do it / Leave as is / Ask me) and apply them. Accepted risks are remembered and not re-asked. Use on "check my phone security", "is remote lock set up", "theft protection", "security posture", "can I lock my phone if it's stolen".
---

# adb-ops: security-posture

## 1. Probe (read-only, ~3 s)

```bash
OUT=$(mktemp -d)
uv run --no-project python -I <skill-dir>/scripts/security-probe.py "$OUT" --serial "$S"
```

`report.json` holds every check with its raw evidence and fix; `items.json` is the form (only checks
that aren't ok); `suggestions.json` the suggested answers. App names come from the label cache
shared with skill `app-audit` (`<workspace>/apps/labels.json`).

What adb can and can't see (Android 16, OnePlus, 2026-12-01):

| Check | Source |
|---|---|
| Theft Detection Lock, Remote Lock | `settings get secure theft_detection_lock_setting` / `remote_lock_setting` (1 = on). Read-only in practice: GMS owns them, switch them in Settings > Google > All services > Theft protection |
| Find Hub on? | **not readable over adb**: check on screen (mobile-mcp) |
| Lock Screen Protector (`com.lsdroid.lsp`, from the Cerberus developer) | active only if `com.lsdroid.lsp/.AccessibilityService` is in `enabled_accessibility_services` |
| Cerberus | package `com.lsdroid.cerberus` |
| Patch age | `ro.build.version.security_patch` |
| Exposure | `screen_off_timeout`, `stay_on_while_plugged_in`, `lock_screen_lock_after_timeout`, `lock_screen_allow_private_notifications` |
| Powerful access | `enabled_accessibility_services`, `appops query-op REQUEST_INSTALL_PACKAGES allow`, `dumpsys device_policy` |

## 2. Form

```bash
feedback-panel new "$OUT/items.json" --template remove-keep-ask --suggest "$OUT/suggestions.json" --name android-security
```

The form's own per-group choices (Do it / Leave as is / Ask me) replace the template's.
Can be combined with skill `app-audit`'s unused-apps group in one form: append its group to `groups`.

## 3. Apply "Do it"

adb-settable (do directly):

```bash
adb -s $S shell settings put system screen_off_timeout 60000
adb -s $S shell settings put global stay_on_while_plugged_in 0
adb -s $S shell settings put secure lock_screen_allow_private_notifications 0
adb -s $S shell appops set <pkg> REQUEST_INSTALL_PACKAGES deny
```

UI-only (drive with mobile-mcp, skill `endpoint-management:android-connect` or the user's own
mobile-mcp; the phone must be unlocked): Theft Detection Lock, Offline Device Lock, Remote Lock
(Settings > Google > All services > Theft protection), Find Hub, accessibility toggles, system
update. Some of these ask for the screen lock or the Google password: hand those to the user.
Re-run the probe afterwards and confirm each check is now ok; don't trust the tap alone.

## 4. Remember

Write every "Leave as is" to `<workspace>/security/decisions.json` so it isn't re-asked:

```json
{"location": {"decision": "skip", "reason": "kept off by choice", "date": "2026-12-01",
              "evidence": {"location_mode": "0"}}}
```

Include `evidence` (copy it from report.json): if the evidence changes later (e.g. more apps get
install-unknown-apps access), the check comes back to the top. Record "Do it" items that were done
as `{"decision": "do", ...}` for the history. Commit `<workspace>` if it is a git repo.
