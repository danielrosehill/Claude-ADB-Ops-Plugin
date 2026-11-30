---
name: free-space
description: Free up storage on an Android phone over ADB - scan what is using the space (apps and their data, app caches, app files under /sdcard/Android such as Telegram or podcast downloads, user folders, large files, old downloads), suggest what to delete with reasons, let the user pick in a feedback form (Remove / Keep for now / Ask me), then delete only what they chose and report the space recovered. Use on "free up space on my phone", "my phone is full", "what's taking up storage", "clean up my Android".
---

# adb-ops: free-space

Find what is filling the phone, suggest deletions, delete only what the user picks.
Nothing is deleted before the user has answered.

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
feedback-panel result <session> --json    # by_choice.remove[] rows carry meta._remove
```

- Run each item's `meta._remove` with `adb -s $S shell '<cmd>'`. Batch `rm` calls; quote paths.
- Apps: `pm uninstall --user 0 <pkg>`, and append a line to `<workspace>/bloatware-log.jsonl` as
  skill `remove-bloatware` describes (see `skills/_shared/workspace.md`).
- **Never** remove `DCIM`, `Pictures` or other personal media, `Documents`, or a whole
  `Android/data/<pkg>` folder unless the user chose that exact item. A user folder item whose
  detail says "excluding the subfolders listed separately" only deletes the files directly in it.
- Items answered Ask me: explain what each is and ask again in chat.
- Notes on items are instructions; follow them.
- Write an outcome per item: `feedback-panel outcome <session> <id> done|failed|skipped "..."`.

## 5. Report

Re-read `dumpsys diskstats | grep Data-Free` and report free space before and after, and the
biggest wins. Some apps (Telegram, podcast players) re-download content automatically: tell the
user which setting to change in the app if that's the cause (e.g. Telegram > Settings > Data and
Storage > Storage Usage > keep media; auto-download). Close the form with `feedback done <session>`.
