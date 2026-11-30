#!/usr/bin/env python3
"""Scan an Android device's storage over adb and write a report plus a feedback form.

Usage: storage-scan.py OUTDIR [--serial SERIAL] [--min-mb 100] [--rules FILE | --no-rules]

Writes to OUTDIR:
  report.json       overview, apps, folders, large files (the full picture, for Claude)
  items.json        feedback-panel items (remove-keep-ask), one item per deletable thing
  suggestions.json  feedback-panel --suggest file: heuristic recommendations with reasons

Standing rules (default <workspace>/free-space/rules.json) turn past decisions into this run's
answers: items matching a "remove" rule get meta._rule and a Remove suggestion (free-space-apply.py
--rules deletes exactly those); items matching a "keep" rule are left out of the form.

Stdlib only. Read-only on the device: it never deletes anything.
"""
import argparse
import fnmatch
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import workspace  # noqa: E402

ROOT = "/storage/emulated/0"  # /sdcard is a symlink; find does not follow it
CACHE_RE = re.compile(r"(^|/)(\.?cache|caches|blob_cache|thumbnails|\.thumbnails|tmp|temp)(/|$)", re.I)
STALE_DAYS = 90


def adb(serial, cmd, check=False):
    args = ["adb"] + (["-s", serial] if serial else []) + ["shell", cmd]
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL)
    if check and r.returncode != 0:
        sys.exit(f"adb failed: {cmd}\n{r.stderr}")
    return r.stdout


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def parse_diskstats(text):
    out, arrays = {}, {}
    for line in text.splitlines():
        m = re.match(r"(Data|System|Cache)-Free: (\d+)K / (\d+)K total", line)
        if m:
            out[m.group(1).lower()] = {"free": int(m.group(2)) * 1024, "total": int(m.group(3)) * 1024}
        m = re.match(r"(App Size|App Data Size|App Cache Size|Photos Size|Videos Size|Audio Size|"
                     r"Downloads Size|System Size|Other Size): (\d+)", line)
        if m:
            out.setdefault("categories", {})[m.group(1)] = int(m.group(2))
        m = re.match(r"(Package Names|App Sizes|App Data Sizes|Cache Sizes): (\[.*\])", line)
        if m:
            arrays[m.group(1)] = json.loads(m.group(2))
    apps = {}
    names = arrays.get("Package Names", [])
    for i, pkg in enumerate(names):
        def at(key):
            v = arrays.get(key, [])
            return v[i] if i < len(v) else 0
        apps[pkg] = {"apk": at("App Sizes"), "data": at("App Data Sizes"), "cache": at("Cache Sizes")}
    return out, apps


def parse_last_used(text):
    last = {}
    for m in re.finditer(r'package=(\S+) .*?lastTimeUsed="([\d-]+ [\d:]+)"', text):
        pkg, ts = m.group(1), m.group(2)
        if ts.startswith("1970"):
            continue
        if ts > last.get(pkg, ""):
            last[pkg] = ts
    return last


def days_since(ts):
    try:
        t = time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return None
    return int((time.time() - t) // 86400)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--serial")
    ap.add_argument("--min-mb", type=int, default=100, help="smallest folder/file/app to list")
    ap.add_argument("--rules", help="standing rules file (default <workspace>/free-space/rules.json)")
    ap.add_argument("--no-rules", action="store_true")
    a = ap.parse_args()
    s, min_b = a.serial, a.min_mb * 1024 * 1024
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)

    model = adb(s, "getprop ro.product.model", check=True).strip()
    diskstats, app_sizes = parse_diskstats(adb(s, "dumpsys diskstats"))
    last_used = parse_last_used(adb(s, "dumpsys usagestats | grep lastTimeUsed"))
    third_party = {l.split(":", 1)[1].strip() for l in adb(s, "pm list packages -3").splitlines() if ":" in l}

    # Directory sizes (KB) for the shared storage tree, one call. du is run per top-level folder
    # and per Android/<data|media|obb>/<pkg>: a single `du` over the whole tree stops silently
    # partway through Android/data on Android 14 (verified 2026-12-01, OnePlus Nord 3), so
    # Android/media and everything after it went missing.
    dirs = {}
    loop = (f'cd {ROOT} && for d in Android/*/* *; do [ "$d" = Android ] && continue; '
            f'[ -d "$d" ] && du -k -d 5 "{ROOT}/$d" 2>/dev/null; done')
    for line in adb(s, loop).splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].isdigit():
            dirs[parts[1].rstrip("/")] = int(parts[0]) * 1024

    # Large files with size and mtime.
    files = []
    raw = adb(s, f"find {ROOT}/ -type f -size +{a.min_mb}M -exec stat -c '%s|%Y|%n' {{}} + 2>/dev/null")
    for line in raw.splitlines():
        p = line.split("|", 2)
        if len(p) == 3 and p[0].isdigit():
            files.append({"path": p[2], "bytes": int(p[0]), "mtime": int(p[1])})
    files.sort(key=lambda f: -f["bytes"])

    # Downloads: every file >= 5 MB, any age.
    downloads = []
    raw = adb(s, f"find {ROOT}/Download/ -type f -size +5M -exec stat -c '%s|%Y|%n' {{}} + 2>/dev/null")
    for line in raw.splitlines():
        p = line.split("|", 2)
        if len(p) == 3 and p[0].isdigit():
            downloads.append({"path": p[2], "bytes": int(p[0]), "mtime": int(p[1])})
    downloads.sort(key=lambda f: -f["bytes"])

    apps = []
    for pkg, sz in app_sizes.items():
        total = sz["apk"] + sz["data"] + sz["cache"]
        lu = last_used.get(pkg)
        apps.append({"package": pkg, "third_party": pkg in third_party, **sz, "total": total,
                     "last_used": lu, "days_unused": days_since(lu) if lu else None})
    apps.sort(key=lambda x: -x["total"])

    report = {"device": {"serial": s, "model": model}, "scanned": time.strftime("%Y-%m-%d %H:%M:%S"),
              "diskstats": diskstats, "apps": apps,
              "folders": sorted(({"path": k, "bytes": v} for k, v in dirs.items() if v >= min_b),
                                key=lambda d: -d["bytes"]),
              "large_files": files, "downloads": downloads}
    (out / "report.json").write_text(json.dumps(report, indent=1))

    # ---------- feedback form ----------
    groups, sugg = [], {}
    now = time.time()

    data = diskstats.get("data", {})
    cat = diskstats.get("categories", {})
    cache_total = cat.get("App Cache Size", 0)
    if cache_total:
        groups.append({"name": "App caches", "description": "Android rebuilds caches as apps need them.",
                       "items": [{"id": "cache:all", "label": "Clear all app caches",
                                  "detail": "pm trim-caches: every app's cache, no data lost",
                                  "size_bytes": cache_total,
                                  "meta": {"_remove": "pm trim-caches 9999G"}}]})
        sugg["cache:all"] = f"{human(cache_total)} of rebuildable cache"

    # Folders: Android/data|media/<pkg>/... and user folders. Show leaves of the big subtrees,
    # i.e. directories >= min whose children are not themselves all listed.
    big = {k: v for k, v in dirs.items() if v >= min_b and k != ROOT}
    def depth(p):
        return p[len(ROOT):].count("/")
    leaves = []
    for p, v in big.items():
        if p in (f"{ROOT}/Android", f"{ROOT}/Android/data", f"{ROOT}/Android/media", f"{ROOT}/Android/obb"):
            continue
        kids = [k for k in big if k.startswith(p + "/") and depth(k) == depth(p) + 1]
        kid_sum = sum(big[k] for k in kids)
        # list a folder if its big children don't explain >= 80% of it (else the children are listed)
        if not kids or kid_sum < 0.8 * v:
            leaves.append(p)
    app_items, user_items = [], []
    for p in sorted(leaves, key=lambda p: -big[p]):
        v = big[p]
        rel = p[len(ROOT) + 1:]
        kids = [k for k in leaves if k.startswith(p + "/")]
        detail = f"/sdcard/{rel}" + (" (excluding the subfolders listed separately)" if kids else "")
        item = {"id": f"path:{p}", "label": rel.split("/")[-1] or rel, "detail": detail, "size_bytes": v,
                "meta": {"_remove": f"rm -rf {shlex.quote(p)}" if not kids else
                         f"find {shlex.quote(p)} -maxdepth 1 -type f -delete"}}
        m = re.match(r"Android/(data|media|obb)/([^/]+)", rel)
        if m:
            item["meta"]["app"] = m.group(2)
            app_items.append(item)
        else:
            user_items.append(item)
        if CACHE_RE.search(rel):
            sugg[item["id"]] = "cache folder: the app rebuilds it"
    if app_items:
        groups.append({"name": "App files in shared storage",
                       "description": "Downloads, media and caches apps keep under /sdcard/Android. "
                                      "Deleting a folder here keeps the app installed.",
                       "items": app_items})
    if user_items:
        groups.append({"name": "Folders", "description": "Your own folders on shared storage.",
                       "items": user_items})

    file_items = []
    for f in files:
        rel = f["path"][len(ROOT) + 1:]
        age = int((now - f["mtime"]) // 86400)
        file_items.append({"id": f"file:{f['path']}", "label": rel.split("/")[-1], "detail": f"/sdcard/{rel}",
                           "size_bytes": f["bytes"], "meta": {"age": f"{age} d",
                                                              "_remove": f"rm -f {shlex.quote(f['path'])}"}})
    if file_items:
        groups.append({"name": f"Files over {a.min_mb} MB", "items": file_items})

    dl_items = []
    for f in downloads:
        if f["bytes"] >= min_b:
            continue  # already listed under large files
        rel = f["path"][len(ROOT) + 1:]
        age = int((now - f["mtime"]) // 86400)
        iid = f"file:{f['path']}"
        dl_items.append({"id": iid, "label": rel.split("/")[-1], "detail": f"/sdcard/{rel}",
                         "size_bytes": f["bytes"], "meta": {"age": f"{age} d",
                                                            "_remove": f"rm -f {shlex.quote(f['path'])}"}})
        if age > 30 and re.search(r"\.(apk|zip|7z|rar|tar|gz|iso|exe|msi|deb)$", f["path"], re.I):
            sugg[iid] = f"installer/archive, {age} days old"
    if dl_items:
        groups.append({"name": "Downloads", "collapsed": True, "items": dl_items})

    app_rows = []
    for x in apps:
        if not x["third_party"] or x["total"] < min_b:
            continue
        lu = f"last used {x['last_used'][:10]}" if x["last_used"] else "no recorded use"
        iid = f"app:{x['package']}"
        app_rows.append({"id": iid, "label": x["package"],
                         "detail": f"app {human(x['apk'])}, data {human(x['data'])}, cache {human(x['cache'])}; {lu}",
                         "size_bytes": x["total"],
                         "meta": {"_remove": f"pm uninstall --user 0 {x['package']}"}})
        if x["days_unused"] is not None and x["days_unused"] > STALE_DAYS:
            sugg[iid] = f"not opened for {x['days_unused']} days"
        elif x["last_used"] is None:
            sugg[iid] = {"choice": "ask", "reason": "no recorded use in usage stats"}
    if app_rows:
        groups.append({"name": "Apps (uninstall)", "description": "Uninstalling removes the app and all its data.",
                       "items": app_rows})

    # ---------- standing rules ----------
    rules_path = None if a.no_rules else Path(a.rules or workspace() / "free-space" / "rules.json")
    rules = json.loads(rules_path.read_text()) if rules_path and rules_path.is_file() else {}
    def key(iid):  # rule match key: id with the storage root stripped, e.g. path:Android/data/x
        return iid.replace(ROOT + "/", "")
    matched = []
    for g in groups:
        kept = []
        for it in g["items"]:
            k = key(it["id"])
            if any(fnmatch.fnmatchcase(k, r["match"]) for r in rules.get("keep", [])):
                continue
            rule = next((r for r in rules.get("remove", []) if fnmatch.fnmatchcase(k, r["match"])), None)
            if rule:
                it["meta"]["_rule"] = rule["match"]
                it.setdefault("tags", []).append("standing rule")
                sugg[it["id"]] = f"standing rule since {rule.get('added', '?')}: {rule.get('reason', '')}".strip()
                matched.append({"id": it["id"], "bytes": it.get("size_bytes", 0), "rule": rule["match"]})
            kept.append(it)
        g["items"] = kept
    groups = [g for g in groups if g["items"]]

    free = data.get("free", 0)
    total = data.get("total", 0)
    items = {"title": f"Free up space on {model}",
             "instructions": f"{human(free)} free of {human(total)}. Remove = delete it; Ask me = tell me more "
                             f"first. Sizes inside app folders are also counted in that app's data size.",
             "groups": groups}
    (out / "items.json").write_text(json.dumps(items, indent=1))
    (out / "suggestions.json").write_text(json.dumps(sugg, indent=1))

    n = sum(len(g["items"]) for g in groups)
    print(json.dumps({"model": model, "free": human(free), "total": human(total), "items": n,
                      "suggested": len(sugg), "rules": str(rules_path) if rules else None,
                      "rule_matches": len(matched), "rule_bytes": human(sum(m["bytes"] for m in matched)),
                      "outdir": str(out)}))


if __name__ == "__main__":
    main()
