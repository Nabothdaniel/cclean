"""Paths and user configuration."""
import json
import os
import sys
from pathlib import Path

HOME = Path.home()
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def config_dir() -> Path:
    if IS_WIN:
        base = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
    elif IS_MAC:
        base = HOME / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config"))
    return base / "cclean"


def state_dir() -> Path:
    if IS_WIN:
        base = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local"))
    elif IS_MAC:
        base = HOME / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local" / "state"))
    return base / "cclean"


CONFIG_FILE = config_dir() / "config.json"
LOG_FILE = state_dir() / "cclean.log"
PID_FILE = state_dir() / "cclean.pid"

DEFAULTS = {
    # how often the daemon wakes up
    "check_interval_minutes": 60,
    # clean when free space on your main drive drops below this
    "min_free_gb": 20,
    # ...or when the caches below add up to more than this
    "max_cache_gb": 5,
    # set false to only warn/notify and never delete on its own
    "auto_clean": True,
    # which caches the daemon may clear. gradle and docker are off by default
    # because clearing them mid-build can break a running build.
    "caches": ["npm", "yarn", "pnpm", "pip", "cargo", "go", "vscode", "temp"],
    # folders to look for old node_modules / target / .next / __pycache__
    "scan_paths": [],
    "scan_days": 30,
    # off by default: deleting node_modules on its own is opt-in
    "scan_auto_delete": False,
    "notify": True,
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print(f"warning: could not read {CONFIG_FILE} ({e}); using defaults", file=sys.stderr)
    return cfg


def init() -> bool:
    """Write the default config if none exists. Returns True if created."""
    if CONFIG_FILE.exists():
        return False
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(DEFAULTS, f, indent=2)
        f.write("\n")
    return True
