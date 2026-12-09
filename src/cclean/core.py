"""Cache definitions and the actual deleting logic."""
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

from .config import HOME, IS_MAC, IS_WIN

GB = 1024 ** 3
LOCAL = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) if IS_WIN else None
APPDATA = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming")) if IS_WIN else None
XDG_CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache"))


def _pick(win, mac, linux):
    return win if IS_WIN else mac if IS_MAC else linux


def _vscode():
    base = _pick(APPDATA / "Code" if IS_WIN else None,
                 HOME / "Library" / "Application Support" / "Code",
                 HOME / ".config" / "Code")
    return [base / "Cache", base / "CachedData", base / "CachedExtensionVSIXs"]


def _temp():
    t = os.environ.get("TEMP")
    return [Path(t)] if IS_WIN and t else []


# key -> (description, [folders], command-or-None)
CACHES = {
    "npm": ("npm cache",
            _pick([LOCAL / "npm-cache"] if IS_WIN else [], [HOME / ".npm" / "_cacache"], [HOME / ".npm" / "_cacache"]),
            None),
    "yarn": ("Yarn cache",
             _pick([LOCAL / "Yarn" / "Cache"] if IS_WIN else [], [HOME / "Library" / "Caches" / "Yarn"], [XDG_CACHE / "yarn"]),
             None),
    "pnpm": ("pnpm store/cache",
             _pick([LOCAL / "pnpm" / "store", LOCAL / "pnpm-cache"] if IS_WIN else [],
                   [HOME / "Library" / "pnpm" / "store", HOME / "Library" / "Caches" / "pnpm"],
                   [HOME / ".local" / "share" / "pnpm" / "store", XDG_CACHE / "pnpm"]),
             None),
    "pip": ("pip cache",
            _pick([LOCAL / "pip" / "Cache"] if IS_WIN else [], [HOME / "Library" / "Caches" / "pip"], [XDG_CACHE / "pip"]),
            None),
    "cargo": ("Cargo registry cache + sources",
              [HOME / ".cargo" / "registry" / "cache", HOME / ".cargo" / "registry" / "src"], None),
    "gradle": ("Gradle caches (can break a running build)", [HOME / ".gradle" / "caches"], None),
    "go": ("Go build cache",
           _pick([LOCAL / "go-build"] if IS_WIN else [], [HOME / "Library" / "Caches" / "go-build"], [XDG_CACHE / "go-build"]),
           None),
    "vscode": ("VS Code caches", _vscode(), None),
    "docker": ("Docker unused images/containers/build cache", [], ["docker", "system", "prune", "-af"]),
    "temp": ("User temp folder (Windows only)", _temp(), None),
}

SCAN_TARGETS = {"node_modules", ".next", "__pycache__", "target", ".gradle"}


# ---------- helpers ----------

def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def disk_anchor():
    return Path.home().anchor or "/"


def disk_usage():
    return shutil.disk_usage(disk_anchor())


def dir_size(path):
    total = 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _rmtree(path):
    def handler(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass  # in use, skip
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=lambda f, p, e: handler(f, p, e))
    else:
        shutil.rmtree(path, onerror=handler)


def remove_dir(path):
    """Delete a folder, return bytes freed."""
    before = dir_size(path)
    _rmtree(path)
    after = dir_size(path) if Path(path).exists() else 0
    return before - after


def clear_contents(path):
    """Delete everything inside a folder but keep the folder."""
    freed = 0
    try:
        children = list(Path(path).iterdir())
    except OSError:
        return 0
    for c in children:
        try:
            if c.is_dir() and not c.is_symlink():
                freed += remove_dir(c)
            else:
                size = 0 if c.is_symlink() else c.stat().st_size
                c.unlink()
                freed += size
        except OSError:
            pass
    return freed


# ---------- caches ----------

def cache_info(keys=None):
    """List of (key, description, size_bytes_or_None, available)."""
    rows = []
    for key, (desc, paths, cmd) in CACHES.items():
        if keys is not None and key not in keys:
            continue
        if cmd:
            rows.append((key, desc, None, shutil.which(cmd[0]) is not None))
        else:
            existing = [p for p in paths if p and Path(p).exists()]
            rows.append((key, desc, sum(dir_size(p) for p in existing), bool(existing)))
    return rows


def clean_cache(key, dry=False, log=print):
    """Clear one cache. Returns bytes freed."""
    desc, paths, cmd = CACHES[key]
    if cmd:
        if shutil.which(cmd[0]) is None:
            return 0
        if dry:
            log(f"[dry-run] would run: {' '.join(cmd)}")
            return 0
        log(f"running: {' '.join(cmd)}")
        try:
            subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            log(f"could not run {cmd[0]}: {e}")
        return 0
    freed = 0
    for p in paths:
        if not p or not Path(p).exists():
            continue
        if dry:
            log(f"[dry-run] would clear {p} ({human(dir_size(p))})")
        else:
            freed += clear_contents(p)
    if not dry:
        log(f"{key}: freed {human(freed)}")
    return freed


# ---------- old project junk ----------

def _is_junk(parent, name):
    if name == "target":  # only Rust / Maven build dirs
        return (Path(parent) / "Cargo.toml").exists() or (Path(parent) / "pom.xml").exists()
    return True


def find_junk(root, days):
    """node_modules etc. not touched for `days` days. Returns [(path, size)] biggest first."""
    root = Path(root).expanduser()
    cutoff = time.time() - days * 86400
    found = []
    for dirpath, dirnames, _ in os.walk(root):
        keep = []
        for d in dirnames:
            full = Path(dirpath) / d
            if d in SCAN_TARGETS and _is_junk(dirpath, d):
                try:
                    newest = max(full.stat().st_mtime, Path(dirpath).stat().st_mtime)
                    if newest <= cutoff:
                        found.append((full, dir_size(full)))
                except OSError:
                    pass
                continue
            if d == ".git" or full.is_symlink():
                continue
            keep.append(d)
        dirnames[:] = keep
    found.sort(key=lambda x: -x[1])
    return found
