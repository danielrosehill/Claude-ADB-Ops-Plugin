#!/usr/bin/env python3
"""Export every user-installed app on an Android device and build an unused-apps feedback form.

Usage:
  app-probe.py OUTDIR [--serial S] [--days 90] [--labels-text FILE]

  --labels-text FILE  merge app names into the label cache from text in mobile-mcp's
                      mobile_list_apps format: "Name (package), Name (package), ..."

Writes to OUTDIR:
  inventory.json   every third-party app: label, version, installer, first install, last update,
                   last used, APK/data/cache size, special access (accessibility, device admin,
                   install-unknown-apps, notification listener)   <- the "app export"
  inventory.md     the same as a readable table
  items.json       feedback-panel form (template remove-keep-ask): apps not opened for --days
  suggestions.json heuristic suggestions

Standing decisions in <workspace>/apps/rules.json (see SKILL.md) are applied: "keep" packages are
left out of the form, "remove" packages are suggested with the saved reason, "background" packages
are tagged and suggested Keep. Labels are cached in <workspace>/apps/labels.json.
Read-only on the device.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import workspace  # noqa: E402

# Platform components that show up as "third-party" because they're updatable; never offer them.
NEVER_OFFER = {"com.google.android.verifier", "com.google.android.safetycore", "com.google.android.contactkeys",
               "com.google.android.apps.pdfviewer", "com.android.vending"}


def adb(serial, cmd):
    args = ["adb"] + (["-s", serial] if serial else []) + ["shell", cmd]
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL).stdout


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024


def load(p, default):
    return json.loads(p.read_text()) if p.is_file() else default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--serial")
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--labels-text")
    a = ap.parse_args()
    s, out = a.serial, Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    ws = workspace() / "apps"
    ws.mkdir(parents=True, exist_ok=True)

    labels = load(ws / "labels.json", {})
    if a.labels_text:
        for name, pkg in re.findall(r"([^,(]+?) \(([\w.]+)\)", Path(a.labels_text).read_text()):
            labels[pkg] = name.strip()
        (ws / "labels.json").write_text(json.dumps(dict(sorted(labels.items())), indent=1, ensure_ascii=False))
    rules = load(ws / "rules.json", {"keep": {}, "remove": {}, "background": {}})

    pkgs = sorted(l.split(":", 1)[1].strip() for l in adb(s, "pm list packages -3").splitlines() if ":" in l)

    # sizes
    arrays = {}
    for line in adb(s, "dumpsys diskstats").splitlines():
        m = re.match(r"(Package Names|App Sizes|App Data Sizes|Cache Sizes): (\[.*\])", line)
        if m:
            arrays[m.group(1)] = json.loads(m.group(2))
    size = {}
    for i, p in enumerate(arrays.get("Package Names", [])):
        g = lambda k: arrays.get(k, [0] * (i + 1))[i] if i < len(arrays.get(k, [])) else 0
        size[p] = {"apk": g("App Sizes"), "data": g("App Data Sizes"), "cache": g("Cache Sizes")}

    # last used: latest lastTimeUsed across all usagestats intervals; the window starts at the
    # oldest timestamp seen (yearly stats), which bounds what "never" can mean.
    last, oldest = {}, None
    for m in re.finditer(r'package=(\S+) .*?lastTimeUsed="([\d-]+ [\d:]+)"',
                         adb(s, "dumpsys usagestats | grep lastTimeUsed")):
        p, ts = m.groups()
        if ts.startswith("1970"):
            continue
        last[p] = max(last.get(p, ""), ts)
        oldest = ts if oldest is None or ts < oldest else oldest

    # package details (one dumpsys for all packages)
    info, cur = {}, None
    for line in adb(s, "dumpsys package packages").splitlines():
        m = re.match(r"\s*Package \[([\w.]+)\]", line)
        if m:
            cur = info.setdefault(m.group(1), {})
            continue
        if cur is None:
            continue
        for key in ("versionName", "firstInstallTime", "lastUpdateTime", "installerPackageName"):
            m = re.match(rf"\s*{key}=(.*)", line)
            if m and key not in cur:
                cur[key] = m.group(1).strip()

    def comp_pkgs(text):
        return {c.split("/")[0] for c in re.split(r"[:\s]+", text.strip()) if "/" in c}
    a11y = comp_pkgs(adb(s, "settings get secure enabled_accessibility_services"))
    listeners = comp_pkgs(adb(s, "settings get secure enabled_notification_listeners"))
    admins = set(re.findall(r"^\s{4}([\w.]+)/[\w.$]+:\s*$", adb(s, "dumpsys device_policy"), re.M))
    installers = set(adb(s, "appops query-op REQUEST_INSTALL_PACKAGES allow").split())

    now = time.time()
    inv = []
    for p in pkgs:
        sz = size.get(p, {"apk": 0, "data": 0, "cache": 0})
        lu = last.get(p)
        days = int((now - time.mktime(time.strptime(lu, "%Y-%m-%d %H:%M:%S"))) // 86400) if lu else None
        access = [n for n, st in (("accessibility", a11y), ("notification-listener", listeners),
                                  ("device-admin", admins), ("install-unknown-apps", installers)) if p in st]
        d = info.get(p, {})
        inv.append({"package": p, "label": labels.get(p), "version": d.get("versionName"),
                    "installer": d.get("installerPackageName"), "first_install": d.get("firstInstallTime"),
                    "last_update": d.get("lastUpdateTime"), "last_used": lu, "days_unused": days,
                    **sz, "total": sum(sz.values()), "special_access": access})
    inv.sort(key=lambda x: (x["label"] or x["package"]).lower())
    dev = {"serial": s, "model": adb(s, "getprop ro.product.model").strip(),
           "scanned": time.strftime("%Y-%m-%d %H:%M:%S"), "usage_window_start": oldest}
    (out / "inventory.json").write_text(json.dumps({"device": dev, "apps": inv}, indent=1, ensure_ascii=False))
    md = [f"# Apps on {dev['model']} ({dev['scanned']})", "",
          f"{len(inv)} user-installed apps. Usage stats go back to {oldest}.", "",
          "| App | Package | Version | Installer | Last used | Size | Special access |", "|---|---|---|---|---|---|---|"]
    for x in inv:
        md.append(f"| {x['label'] or ''} | `{x['package']}` | {x['version'] or ''} | {x['installer'] or ''} | "
                  f"{(x['last_used'] or 'not in window')[:10]} | {human(x['total'])} | {', '.join(x['special_access'])} |")
    (out / "inventory.md").write_text("\n".join(md) + "\n")

    # form
    rows, sugg, skipped_keep = [], {}, 0
    for x in sorted(inv, key=lambda x: -x["total"]):
        p = x["package"]
        if p in NEVER_OFFER or (x["days_unused"] is not None and x["days_unused"] <= a.days):
            continue
        if p in rules.get("keep", {}):
            skipped_keep += 1
            continue
        when = (f"last opened {x['last_used'][:10]} ({x['days_unused']} d)" if x["last_used"]
                else f"not opened since at least {(oldest or '?')[:10]}")
        extra = f" · {', '.join(x['special_access'])}" if x["special_access"] else ""
        iid = f"app:{p}"
        row = {"id": iid, "label": x["label"] or p, "detail": f"{p} · {when}{extra}", "size_bytes": x["total"],
               "meta": {"_remove": f"pm uninstall --user 0 {p}"}}
        if p in rules.get("background", {}):
            row["tags"] = ["background helper"]
            sugg[iid] = {"choice": "keep", "reason": rules["background"][p] or "works without being opened"}
        if p in rules.get("remove", {}):
            sugg[iid] = rules["remove"][p] or "standing rule: remove"
        elif x["special_access"] and iid not in sugg:
            sugg[iid] = {"choice": "ask", "reason": f"unused but holds {', '.join(x['special_access'])}: attack surface"}
        rows.append(row)
    form = {"title": f"Apps not opened for {a.days}+ days ({dev['model']}, {dev['scanned'][:10]})",
            "instructions": f"Remove uninstalls the app and its data. Usage stats go back to {(oldest or '?')[:10]}; "
                            "'background helper' apps work without being opened. Apps you keep are remembered "
                            "and left out next time.",
            "groups": [{"name": "Unused apps", "items": rows}]}
    (out / "items.json").write_text(json.dumps(form, indent=1, ensure_ascii=False))
    (out / "suggestions.json").write_text(json.dumps(sugg, indent=1, ensure_ascii=False))
    print(json.dumps({"model": dev["model"], "apps": len(inv), "unused": len(rows), "kept_by_rule": skipped_keep,
                      "unlabelled": sum(1 for x in inv if not x["label"]), "usage_window_start": oldest,
                      "outdir": str(out)}))


if __name__ == "__main__":
    main()
