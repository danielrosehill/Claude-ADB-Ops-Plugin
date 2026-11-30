#!/usr/bin/env python3
"""Delete chosen items from a storage-scan.py run and record the run.

Usage:
  free-space-apply.py OUTDIR --serial S --ids ID [ID ...]      # explicit item ids from items.json
  free-space-apply.py OUTDIR --serial S --rules                # every item a remove rule matched
  free-space-apply.py OUTDIR --serial S --feedback SESSION     # every item answered Remove in the form
  add --dry-run to list what would go, with sizes, and delete nothing.

Runs each item's meta._remove on the device, writes feedback-panel outcomes when --feedback is
given, and appends one JSON line per run to <workspace>/free-space/runs.jsonl:
  {"ts","device","model","free_before","free_after","items":[{"id","bytes","result","rule"?}]}
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace import workspace  # noqa: E402


def adb(serial, cmd):
    # stdin=DEVNULL: adb shell reads stdin and would swallow the caller's input (a `while read`
    # loop over targets stopped after the first item for exactly this reason, 2026-12-01).
    r = subprocess.run(["adb", "-s", serial, "shell", cmd], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, errors="replace")
    return r.returncode, r.stdout, r.stderr


def free_bytes(serial):
    _, out, _ = adb(serial, "dumpsys diskstats | grep Data-Free")
    m = re.search(r"Data-Free: (\d+)K", out)
    return int(m.group(1)) * 1024 if m else None


def gb(n):
    return f"{n / 2**30:.1f} GB" if n is not None else "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--serial", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--ids", nargs="+")
    g.add_argument("--rules", action="store_true")
    g.add_argument("--feedback")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    out = Path(a.outdir)
    items = {i["id"]: i for grp in json.loads((out / "items.json").read_text())["groups"] for i in grp["items"]}
    report = json.loads((out / "report.json").read_text())

    if a.ids:
        chosen = a.ids
    elif a.rules:
        chosen = [i for i, it in items.items() if it.get("meta", {}).get("_rule")]
    else:
        r = subprocess.run(["feedback-panel", "result", a.feedback, "--json"], capture_output=True, text=True)
        chosen = [row["id"] for row in json.loads(r.stdout).get("by_choice", {}).get("remove", [])]
    missing = [i for i in chosen if i not in items]
    if missing:
        sys.exit(f"not in items.json: {missing}")
    if not chosen:
        print(json.dumps({"removed": 0, "note": "nothing chosen"}))
        return

    if a.dry_run:
        for i in chosen:
            it = items[i]
            print(f"{gb(it.get('size_bytes', 0)):>9}  {it['detail']}  [{it['meta'].get('_rule', 'chosen')}]")
        print(f"total {gb(sum(items[i].get('size_bytes', 0) for i in chosen))}")
        return

    before = free_bytes(a.serial)
    rows = []
    for i in chosen:
        it = items[i]
        code, _, err = adb(a.serial, it["meta"]["_remove"] + " && echo __ok")
        ok = code == 0 and "__ok" in _
        row = {"id": i, "bytes": it.get("size_bytes", 0), "result": "done" if ok else "failed"}
        if it["meta"].get("_rule"):
            row["rule"] = it["meta"]["_rule"]
        if not ok:
            row["error"] = err.strip()[:300]
        rows.append(row)
        print(f"{row['result']:6} {gb(row['bytes']):>9}  {it['detail']}")
        if a.feedback:
            subprocess.run(["feedback-panel", "outcome", a.feedback, i, row["result"],
                            "deleted" if ok else row.get("error", "failed")],
                           capture_output=True, stdin=subprocess.DEVNULL)
    after = free_bytes(a.serial)

    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "device": a.serial,
           "model": report["device"]["model"], "free_before": before, "free_after": after, "items": rows}
    log = workspace() / "free-space" / "runs.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps({"free_before": gb(before), "free_after": gb(after),
                      "done": sum(r["result"] == "done" for r in rows),
                      "failed": sum(r["result"] == "failed" for r in rows), "log": str(log)}))


if __name__ == "__main__":
    main()
