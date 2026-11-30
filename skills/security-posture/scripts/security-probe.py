#!/usr/bin/env python3
"""Check an Android phone's security and anti-theft posture over adb and build a feedback form.

Usage: security-probe.py OUTDIR [--serial S]

Writes to OUTDIR:
  report.json       every check: id, status (ok|warn|info), evidence (raw values), fix
  items.json        feedback-panel form (choices Do it / Leave as is / Ask me), one item per
                    non-ok check; checks the user already settled are in a collapsed group
  suggestions.json  suggested answer per item

Standing decisions: <workspace>/security/decisions.json, {check_id: {"decision": "do|skip",
"reason": "...", "date": "YYYY-MM-DD"}}. A check decided "skip" (accepted risk) is shown collapsed
and pre-suggested "Leave as is"; it only comes back to the top if its evidence changes.
Read-only on the device.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import workspace  # noqa: E402

ANTI_THEFT = {  # package: what it is
    "com.lsdroid.cerberus": "Cerberus anti-theft",
    "com.lsdroid.lsp": "Lock Screen Protector (LSDroid): blocks power-off / quick settings on the lock screen",
    "com.prey": "Prey anti-theft",
    "com.google.android.apps.adm": "Find Hub (Google Find My Device)",
}


def adb(serial, cmd):
    args = ["adb"] + (["-s", serial] if serial else []) + ["shell", cmd]
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--serial")
    a = ap.parse_args()
    s, out = a.serial, Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    g = lambda ns, k: adb(s, f"settings get {ns} {k}")
    prop = lambda k: adb(s, f"getprop {k}")
    labels = json.loads((workspace() / "apps" / "labels.json").read_text()) \
        if (workspace() / "apps" / "labels.json").is_file() else {}
    name = lambda p: labels.get(p, p)

    pkgs = {l.split(":", 1)[1] for l in adb(s, "pm list packages").splitlines() if ":" in l}
    a11y_raw = g("secure", "enabled_accessibility_services")
    a11y = sorted({c.split("/")[0] for c in a11y_raw.split(":") if "/" in c})
    installers = sorted(adb(s, "appops query-op REQUEST_INSTALL_PACKAGES allow").split())
    admins = sorted(set(re.findall(r"^\s{4}([\w.]+)/[\w.$]+:\s*$", adb(s, "dumpsys device_policy"), re.M)))
    patch = prop("ro.build.version.security_patch")
    patch_age = (date.today() - date.fromisoformat(patch)).days if re.match(r"\d{4}-\d\d-\d\d$", patch) else None
    timeout_ms = int(g("system", "screen_off_timeout") or 0)

    checks = []
    def add(cid, label, ok, evidence, detail, fix, suggest="do", status=None):
        checks.append({"id": cid, "label": label, "status": status or ("ok" if ok else "warn"),
                       "evidence": evidence, "detail": detail, "fix": fix, "suggest": suggest})

    # --- integrity basics
    add("encryption", "Storage encrypted", prop("ro.crypto.state") == "encrypted",
        {"ro.crypto.state": prop("ro.crypto.state"), "ro.crypto.type": prop("ro.crypto.type")},
        "File-based encryption protects data if the phone is taken.", "Cannot be enabled after the fact; factory reset.")
    add("bootloader", "Bootloader locked, verified boot green",
        prop("ro.boot.flash.locked") == "1" and prop("ro.boot.verifiedbootstate") == "green",
        {"flash.locked": prop("ro.boot.flash.locked"), "verifiedbootstate": prop("ro.boot.verifiedbootstate")},
        "An unlocked bootloader lets a thief bypass the lock screen.", "Relock the bootloader (wipes the phone).")
    add("security-patch", "Security patch is recent", patch_age is not None and patch_age <= 90,
        {"security_patch": patch, "age_days": patch_age, "build": prop("ro.build.display.id")},
        f"Security patch level {patch} ({patch_age} days old).", "Settings > About > Software update.")
    add("screen-lock", "A screen lock is set", g("secure", "lockscreen.disabled") in ("0", "null"),
        {"lockscreen.disabled": g("secure", "lockscreen.disabled")},
        "Without a PIN/pattern nothing else here matters.", "Settings > Security > Screen lock.")
    # --- anti-theft
    tdl = g("secure", "theft_detection_lock_setting")
    add("theft-detection-lock", "Theft Detection Lock (+ Offline Device Lock) on", tdl == "1",
        {"theft_detection_lock_setting": tdl, "supported": g("secure", "theft_detection_lock_supported")},
        "Locks the screen when it senses a snatch-and-run or goes offline for a long time.",
        "Settings > Google > All services > Theft protection (UI only; GMS owns the setting).")
    rl = g("secure", "remote_lock_setting")
    add("remote-lock", "Remote Lock on", rl == "1", {"remote_lock_setting": rl},
        "Lock the phone from android.com/lock with just the phone number.",
        "Settings > Google > All services > Theft protection > Remote Lock (UI only).")
    installed = {p: d for p, d in ANTI_THEFT.items() if p in pkgs}
    lsp_on = any(c.startswith("com.lsdroid.lsp/") for c in a11y_raw.split(":"))
    add("find-hub", "Find Hub installed (check it is on)", "com.google.android.apps.adm" in pkgs,
        {"installed": "com.google.android.apps.adm" in pkgs},
        "Whether Find My Device is switched on can't be read over adb: check on screen.",
        "Open Find Hub, or Settings > Google > All services > Find Hub.", status="info")
    if "com.lsdroid.lsp" in pkgs:
        add("lock-screen-protector", "Lock Screen Protector active", lsp_on,
            {"installed": True, "accessibility_enabled": lsp_on},
            "Installed; it only works with its accessibility service on.",
            "Open the app and grant accessibility, or uninstall it.", suggest="ask")
    add("anti-theft-app", "A full anti-theft app (Cerberus, Prey) installed",
        any(p in pkgs for p in ("com.lsdroid.cerberus", "com.prey")),
        {"installed": sorted(installed)}, "Adds thief photos, SIM-change alerts, remote commands. "
        "Built-in Theft protection + Find Hub cover locate/lock/erase.", "Install from Play if wanted.", suggest="skip")
    # --- exposure while unlocked
    add("screen-timeout", "Screen timeout 2 min or less", 0 < timeout_ms <= 120000,
        {"screen_off_timeout_ms": timeout_ms},
        f"Screen stays on {timeout_ms // 60000} min: a phone snatched in use stays unlocked that long.",
        "adb: settings put system screen_off_timeout 60000")
    stay = g("global", "stay_on_while_plugged_in")
    add("stay-awake", "'Stay awake while charging' off", stay in ("0", "null", ""),
        {"stay_on_while_plugged_in": stay}, "The screen never sleeps, so never locks, on a charger.",
        "adb: settings put global stay_on_while_plugged_in 0")
    add("lock-delay", "Locks within 30 s of screen off", int(g("secure", "lock_screen_lock_after_timeout") or 0) <= 30000,
        {"lock_screen_lock_after_timeout_ms": g("secure", "lock_screen_lock_after_timeout")},
        "Delay between screen off and lock.", "Settings > Security > Screen lock settings.")
    add("lockscreen-notifications", "Private notification content hidden on the lock screen",
        g("secure", "lock_screen_allow_private_notifications") == "0",
        {"lock_screen_allow_private_notifications": g("secure", "lock_screen_allow_private_notifications")},
        "2FA codes and messages readable without unlocking.",
        "adb: settings put secure lock_screen_allow_private_notifications 0")
    # --- powerful access
    add("accessibility", f"{len(a11y)} apps with accessibility access", len(a11y) == 0,
        {"apps": a11y}, "Each can read the screen and act as you: " + ", ".join(name(p) for p in a11y) + ".",
        "Settings > Accessibility > Installed apps: turn off the ones not used.", suggest="ask", status="info" if a11y else None)
    add("unknown-sources", f"{len(installers)} apps allowed to install other apps", len(installers) == 0,
        {"apps": installers}, ", ".join(name(p) for p in installers) + ".",
        "adb: appops set <pkg> REQUEST_INSTALL_PACKAGES deny", suggest="ask", status="info" if installers else None)
    add("device-admins", f"{len(admins)} device admin apps", True, {"apps": admins},
        ", ".join(name(p) for p in admins) + ".", "Settings > Security > Device admin apps.", status="info")
    # --- debugging
    add("adb", "USB/wireless debugging off", g("global", "adb_enabled") != "1",
        {"adb_enabled": g("global", "adb_enabled"), "adb_wifi_enabled": g("global", "adb_wifi_enabled"),
         "development_settings_enabled": g("global", "development_settings_enabled")},
        "Anyone holding the unlocked phone can authorise a computer.", "Developer options > USB/Wireless debugging.",
        suggest="skip")
    loc = g("secure", "location_mode")
    add("location", "Location on (Find Hub can show where the phone is)", loc not in ("0", ""),
        {"location_mode": loc}, "Remote lock/erase work without it; locating doesn't.", "Quick settings > Location.",
        suggest="skip")

    dec_path = workspace() / "security" / "decisions.json"
    decisions = json.loads(dec_path.read_text()) if dec_path.is_file() else {}
    report = {"device": {"serial": s, "model": prop("ro.product.model"), "android": prop("ro.build.version.release")},
              "scanned": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": checks}
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))

    open_items, settled, sugg = [], [], {}
    for c in checks:
        if c["status"] == "ok":
            continue
        iid = f"sec:{c['id']}"
        item = {"id": iid, "label": c["label"] + (" — no" if c["status"] == "warn" else ""),
                "detail": c["detail"], "meta": {"fix": c["fix"]}}
        d = decisions.get(c["id"])
        if d and d.get("decision") == "skip" and d.get("evidence") in (None, c["evidence"]):
            sugg[iid] = {"choice": "skip", "reason": f"accepted {d.get('date', '')}: {d.get('reason', '')}"}
            settled.append(item)
        else:
            sugg[iid] = {"choice": c["suggest"], "reason": c["fix"]}
            open_items.append(item)
    choices = [{"id": "do", "label": "Do it", "tone": "ok"}, {"id": "skip", "label": "Leave as is", "tone": "neutral"},
               {"id": "ask", "label": "Ask me", "tone": "warn"}]
    groups = [{"name": "Security and anti-theft", "choices": choices, "items": open_items}]
    if settled:
        groups.append({"name": "Accepted before", "choices": choices, "collapsed": True, "items": settled})
    ok = [c["label"] for c in checks if c["status"] == "ok"]
    form = {"title": f"Security posture ({report['device']['model']}, {report['scanned'][:10]})",
            "instructions": "Already fine: " + "; ".join(ok) + ".", "groups": groups}
    (out / "items.json").write_text(json.dumps(form, indent=1, ensure_ascii=False))
    (out / "suggestions.json").write_text(json.dumps(sugg, indent=1, ensure_ascii=False))
    print(json.dumps({"ok": len(ok), "warn": sum(c["status"] == "warn" for c in checks),
                      "info": sum(c["status"] == "info" for c in checks), "settled": len(settled),
                      "outdir": str(out)}))


if __name__ == "__main__":
    main()
