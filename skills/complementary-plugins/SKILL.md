---
name: complementary-plugins
description: List and install plugins that complement adb-ops: digital-evidence, tasker-adb. Use on "what goes with this plugin", "related plugins".
---

# Complementary plugins

Plugins that split a job with `adb-ops` or hand work to and from it.

| Plugin | Marketplace | What it adds | Repo |
|--------|-------------|--------------|------|
| `digital-evidence` | `danielrosehill` | General-purpose digital-evidence processing: capture (web pages, Android devices over ADB), hash, OpenTimestamps, ExifTool/MediaInfo metadata, BagIt… | https://github.com/danielrosehill/Claude-Digital-Evidence-Plugin |
| `tasker-adb` | `danielrosehill` | Tasker on Android over ADB: build profiles via its editor | https://github.com/danielrosehill/Claude-Tasker-ADB-Plugin |

## Procedure

1. Show the table above. Mark any plugin already installed (`claude plugins list`).
2. For each one the user wants, install it:
   ```bash
   claude plugins marketplace add danielrosehill/Claude-Code-Plugins   # once per machine
   claude plugins install digital-evidence@danielrosehill
   claude plugins install tasker-adb@danielrosehill
   ```
3. If the user's setup discovers skills on demand instead of installing plugins (a skills catalogue or
   gateway), say so and don't install: search the catalogue for the plugin name instead.

## How they fit

- adb-ops handles the phone and the ADB connection, tasker-adb builds Tasker profiles over it.
- adb-ops pulls screenshots and media off the phone, digital-evidence hashes, timestamps and packages them.
