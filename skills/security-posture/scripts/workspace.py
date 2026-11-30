"""Resolve the adb-ops workspace (see skills/_shared/workspace.md).

Order: $ADB_OPS_DATA_DIR, $CLAUDE_USER_DATA/adb-ops, PLUGIN_DATA_ROOT from
${XDG_CONFIG_HOME:-~/.config}/plugin-data.env (pattern "overlay"/"custom"), then
${XDG_DATA_HOME:-~/.local/share}/claude-plugins/adb-ops.
"""
import os
from pathlib import Path


def workspace() -> Path:
    if os.environ.get("ADB_OPS_DATA_DIR"):
        return Path(os.environ["ADB_OPS_DATA_DIR"]).expanduser()
    if os.environ.get("CLAUDE_USER_DATA"):
        return Path(os.environ["CLAUDE_USER_DATA"]).expanduser() / "adb-ops"
    env = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "plugin-data.env"
    if env.is_file():
        conf = {}
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"')
        if conf.get("ADB_OPS_DATA_DIR"):
            return Path(conf["ADB_OPS_DATA_DIR"]).expanduser()
        if conf.get("PLUGIN_DATA_PATTERN") in ("overlay", "custom") and conf.get("PLUGIN_DATA_ROOT"):
            return Path(conf["PLUGIN_DATA_ROOT"]).expanduser() / "adb-ops"
    return Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "claude-plugins" / "adb-ops"
