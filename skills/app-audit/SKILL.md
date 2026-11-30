---
name: app-audit
description: Export the full list of apps on an Android phone over ADB (name, version, installer, install date, last used, size, special access such as accessibility, device admin or install-unknown-apps) and find apps not opened in a long time, then let the user pick which to uninstall in a feedback form (Remove / Keep for now / Ask me). Keep and remove answers are remembered, so the next audit only asks about new candidates. Use on "unused apps", "what apps haven't I used", "export my app list", "app inventory", "which apps can I delete".
---

# adb-ops: app-audit

## 1. Probe (read-only, ~5 s)

```bash
OUT=$(mktemp -d)
uv run --no-project python -I <skill-dir>/scripts/app-probe.py "$OUT" --serial "$S" [--days 90] [--labels-text names.txt]
```

Output: `inventory.json` + `inventory.md` (the app export: every user-installed app), and a
form `items.json` + `suggestions.json` of apps not opened for `--days`.

**App names.** adb can't read app labels (`cmd package query-activities` gives only resource ids,
`nonLocalizedLabel=null`). Names come from the cache `<workspace>/apps/labels.json`. When the
probe reports many `unlabelled`, get names from mobile-mcp `mobile_list_apps` (format
`Name (package), Name (package), ...`), write that text to a file and pass `--labels-text FILE`;
it is merged into the cache.

**"Not opened" has a floor.** Last-used comes from `dumpsys usagestats`, whose yearly bucket only
goes back so far; the probe prints `usage_window_start`. An app with no entry was not opened since
then, not necessarily never. Compare `first_install`: when most apps share one install date (phone
restored from backup), "not opened since" that date means never opened on this phone.

**Background apps** (Tasker plugins, widgets, licence keys, backup, screen filters, notification
tools) work without ever being opened. Don't suggest removing them: record them under
`background` in rules.json.

## 2. Form

Add your own judgement to `suggestions.json` before opening (factual reasons: "never opened, 559 MB",
"Lite duplicate: the paid version is installed", "remote-access app never opened: attack surface").
Unused apps that still hold accessibility, device-admin or install-unknown-apps access are
suggested Ask me automatically.

```bash
feedback-panel new "$OUT/items.json" --template remove-keep-ask --suggest "$OUT/suggestions.json" --name android-unused-apps
```

## 3. Act and remember

- Remove: `adb -s $S shell pm uninstall --user 0 <pkg>` (the item's `meta._remove`), outcome per
  item, and a line in `<workspace>/bloatware-log.jsonl` (format in skill `remove-bloatware`;
  restore with `cmd package install-existing <pkg>`). Uninstalling a device-admin app needs its
  admin removed first (Settings > Security > Device admin apps).
- **Remember every answer** in `<workspace>/apps/rules.json`, so the next audit only shows new
  candidates:

```json
{"keep":       {"com.example.app": "2026-12-01: use it on trips"},
 "remove":     {"com.example.junk": "2026-12-01: reinstalled by OEM update, remove again"},
 "background": {"com.joaomgcd.autotools": "Tasker plugin"}}
```

  Keep for now → `keep` (with the date and the user's note); background helpers the user confirmed
  → `background`; Remove → nothing to remember unless it can come back (OEM reinstall), then
  `remove`. Ask me: explain in chat, then record the answer the same way.
- Close the form (`feedback done <session>`), commit `<workspace>` if it is a git repo.
