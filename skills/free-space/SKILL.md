---
name: free-space
description: Free up storage on an Android phone over ADB - scan what is using the space (apps and their data, app caches, app files under /sdcard/Android such as Telegram or podcast downloads, user folders, large files, old downloads), suggest what to delete with reasons, let the user pick in a feedback form (Remove / Keep for now / Ask me), then delete only what they chose and report the space recovered. Use on "free up space on my phone", "my phone is full", "what's taking up storage", "clean up my Android".
---

# adb-ops: free-space

Find what is filling the phone, suggest deletions, delete only what the user picks.
Nothing is deleted before the user has answered.

## Quick rerun (standing rules)

Every decision worth repeating is a rule in `<workspace>/free-space/rules.json`; every run is a
line in `<workspace>/free-space/runs.jsonl` (`<workspace>`: `scripts/workspace.py`, which follows
`skills/_shared/workspace.md`). When the user says "free up space again" / "rerun free-space":

```bash
OUT=$(mktemp -d); D=<skill-dir>/scripts
uv run --no-project python -I $D/storage-scan.py "$OUT" --serial "$S"          # prints rule_matches, rule_bytes
uv run --no-project python -I $D/free-space-apply.py "$OUT" --serial "$S" --rules --dry-run
```

Show the dry-run list and total in one message, get one yes, then run the same command without
`--dry-run`. Open the form (step 3) only if the user wants to look at what's new; items the
rules cover are tagged "standing rule", `keep` matches are left out.

rules.json:

```json
{"remove": [{"match": "path:Android/data/org.telegram.messenger/files/Telegram/Telegram Video*",
             "reason": "Telegram re-downloads on open", "added": "2026-12-01"}],
 "keep":   [{"match": "path:Content/*", "reason": "my own media"}]}
```

`match` is an fnmatch glob on the item id with `/storage/emulated/0/` stripped: `path:<rel>`,
`file:<rel>`, `app:<package>`, `cache:all`. After a form round, add a rule for each Remove/Keep
that will recur (re-downloadable media, caches, folders the user always keeps); one-offs (an old
model, a single video) stay out. Tell the user which rules you added. Settings changed in an app
to stop the growth go in the run's `notes`.

## 1. Connect

`adb devices` must show the phone as `device`. If not, use skill `wireless-adb` or `usb-adb`.
With more than one device, pass `-s <serial>` everywhere (below: `$S`).

## 2. Scan (read-only, ~5 s)

```bash
OUT=$(mktemp -d)
uv run --no-project python -I <skill-dir>/scripts/storage-scan.py "$OUT" --serial "$S" [--min-mb 100]
```

(`python3 <script> ...` works too; stdlib only.) It prints a one-line JSON summary and writes:

- `report.json`: free/total, diskstats categories, every app's APK/data/cache size and last-used
  date, folder sizes, files over `--min-mb`, downloads over 5 MB.
- `items.json`: a feedback-panel form, one item per deletable thing, grouped:
  App caches (one item: `pm trim-caches`), App files in shared storage (`/sdcard/Android/{data,media}/<pkg>/...`),
  Folders, Files over N MB, Downloads, Apps (uninstall, third-party only).
  Every item carries its delete command in hidden `meta._remove`.
- `suggestions.json`: heuristic picks with reasons: all app caches; folders named cache/thumbnails/tmp;
  installers and archives in Download older than 30 days; apps not opened for 90+ days
  (Remove); apps with no recorded use (Ask me).

How it measures (so you can trust or question the numbers):

| What | Source |
|------|--------|
| Free / total, category totals | `dumpsys diskstats` |
| Per-app APK, data, cache | `dumpsys diskstats` arrays `Package Names` / `App Sizes` / `App Data Sizes` / `Cache Sizes` |
| Last used | latest `lastTimeUsed` per package in `dumpsys usagestats` (1970 = never) |
| Folder sizes | `du -k -d 5` run separately per top-level folder and per `Android/<data\|media\|obb>/<pkg>` |
| Large files, downloads | `find /storage/emulated/0/ -type f -size +NM -exec stat` |

Gotchas found while building this (Android 14, OnePlus Nord 3, 2026-12-01):

- Use `/storage/emulated/0/`, not `/sdcard`: `/sdcard` is a symlink and `find /sdcard` returns nothing.
- One `du` over the whole tree stops silently partway through `Android/data` (permission-denied
  folders such as `com.sygic.aura/files/offline_maps`), so everything after it, including
  `Android/media`, was missing. The script runs `du` per folder for that reason.
- An app's data size in diskstats includes its files under `/sdcard/Android/data|media/<pkg>`, so
  the same bytes can appear both under the app and under App files. Never add the groups up.
- Per-app cache clearing needs root; without it, `pm trim-caches` clears every app's cache at once.

## 3. Show the user the picture, then the form

In chat, give a short summary: free/total, and the 5-10 biggest consumers with a one-line
recommendation each (e.g. "Telegram's auto-downloaded videos, 44.6 GB: delete the folder, Telegram
re-downloads on demand"). Look into anything unfamiliar before recommending it; add your own
judgement to `suggestions.json` (format `{id: "reason"}` or `{id: {"choice": "ask", "reason": "..."}}`),
e.g. folders that are clearly re-downloadable media, or obsolete app versions.

If `feedback-panel` is on PATH (the `feedback` plugin), open the form:

```bash
feedback-panel new "$OUT/items.json" --template remove-keep-ask --suggest "$OUT/suggestions.json" --name android-free-space
```

Tell the user the item count and to press **Submit**, then wait (`feedback-panel wait <session>`
in the background). Without `feedback-panel`, show the top candidates as a numbered table and ask
which to remove.

## 4. Act on Remove only

```bash
uv run --no-project python -I <skill-dir>/scripts/free-space-apply.py "$OUT" --serial "$S" --feedback <session> [--dry-run]
# or --ids <id> ... for items agreed in chat
```

It runs each chosen item's `meta._remove`, writes the form outcomes, and logs the run (free space
before/after, every item) to `runs.jsonl`. If you run adb yourself in a shell loop, give it
`</dev/null`: `adb shell` reads stdin and a `while read` loop stops after the first item.

- Apps: `pm uninstall --user 0 <pkg>`, and append a line to `<workspace>/bloatware-log.jsonl` as
  skill `remove-bloatware` describes (see `skills/_shared/workspace.md`).
- **Never** remove `DCIM`, `Pictures` or other personal media, `Documents`, or a whole
  `Android/data/<pkg>` folder unless the user chose that exact item. A user folder item whose
  detail says "excluding the subfolders listed separately" only deletes the files directly in it.
- Items answered Ask me: explain what each is and ask again in chat.
- Notes on items are instructions; follow them.

## 5. Report

Re-read `dumpsys diskstats | grep Data-Free` and report free space before and after, and the
biggest wins. Some apps (Telegram, podcast players) re-download content automatically: tell the
user which setting to change in the app if that's the cause (e.g. Telegram > Settings > Data and
Storage > Storage Usage > keep media; auto-download). Close the form with `feedback done <session>`, then update
`rules.json` (see Quick rerun).

Telegram (tested 2026-12-01, Telegram for Android, via mobile-mcp): Settings > Data and Storage >
Automatic media download has three switches, "When using mobile data", "When connected to Wi-Fi"
and "When roaming"; each shows "Disabled" once off. Media under
`Android/data/org.telegram.messenger/files/Telegram/` is safe to delete: chats keep a placeholder
and re-download on tap.

After `pm trim-caches`, diskstats' "App Cache Size" can keep reporting the old total for a while
(4.9 GB before and after, 2026-12-01): judge it by `Data-Free`, not that figure.
