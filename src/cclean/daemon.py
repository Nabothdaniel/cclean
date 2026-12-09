"""The long-running background loop."""
import logging
import os
import signal
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler

from . import config
from .core import GB, cache_info, clean_cache, disk_usage, find_junk, human, remove_dir


def pid_alive(pid):
    if pid <= 0:
        return False
    if config.IS_WIN:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def running_pid():
    try:
        pid = int(config.PID_FILE.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def make_logger(to_console):
    config.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("cclean")
    log.setLevel(logging.INFO)
    log.handlers.clear()
    fmt = logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(config.LOG_FILE, maxBytes=512_000, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if to_console:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)
    return log


def notify(title, msg):
    """Best-effort desktop notification. Never raises."""
    try:
        if config.IS_WIN:
            t, m = title.replace("'", "''"), msg.replace("'", "''")
            ps = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing;"
                  "$n=New-Object System.Windows.Forms.NotifyIcon;"
                  "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
                  f"$n.ShowBalloonTip(6000,'{t}','{m}',[System.Windows.Forms.ToolTipIcon]::Info);"
                  "Start-Sleep 7;$n.Dispose()")
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                             creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif config.IS_MAC:
            t, m = title.replace('"', '\\"'), msg.replace('"', '\\"')
            subprocess.Popen(["osascript", "-e", f'display notification "{m}" with title "{t}"'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["notify-send", title, msg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def tick(cfg, log, dry=False):
    """One check. Returns bytes freed."""
    usage = disk_usage()
    rows = cache_info(cfg["caches"])
    cache_total = sum(r[2] or 0 for r in rows)
    log.info("free %s of %s | caches %s", human(usage.free), human(usage.total), human(cache_total))

    reasons = []
    if usage.free < cfg["min_free_gb"] * GB:
        reasons.append(f"free space {human(usage.free)} is below {cfg['min_free_gb']} GB")
    if cache_total > cfg["max_cache_gb"] * GB:
        reasons.append(f"caches use {human(cache_total)} (limit {cfg['max_cache_gb']} GB)")
    if not reasons:
        return 0

    why = "; ".join(reasons)
    if not cfg["auto_clean"]:
        log.info("needs cleaning (%s) but auto_clean is off", why)
        if cfg["notify"]:
            notify("cclean", f"Time to clean: {why}. Run: cclean clean")
        return 0

    log.info("cleaning: %s", why)
    freed = 0
    for key in cfg["caches"]:
        if key in dict((r[0], r) for r in rows) or key == "docker":
            freed += clean_cache(key, dry=dry, log=log.info)

    if cfg["scan_auto_delete"] and cfg["scan_paths"] and disk_usage().free < cfg["min_free_gb"] * GB:
        for root in cfg["scan_paths"]:
            for path, size in find_junk(root, cfg["scan_days"]):
                if dry:
                    log.info("[dry-run] would delete %s (%s)", path, human(size))
                else:
                    log.info("deleting old %s (%s)", path, human(size))
                    freed += remove_dir(path)

    log.info("cycle done, freed about %s", human(freed))
    if cfg["notify"] and not dry:
        notify("cclean", f"Freed about {human(freed)}. Free space now {human(disk_usage().free)}.")
    return freed


def run(once=False, dry=False, console=False):
    existing = running_pid()
    if existing and existing != os.getpid() and not once:
        print(f"cclean daemon is already running (pid {existing}).")
        return 1

    log = make_logger(console or once)
    if not once:
        config.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.PID_FILE.write_text(str(os.getpid()))

    stop = {"flag": False}

    def _stop(*_):
        stop["flag"] = True

    signal.signal(signal.SIGINT, _stop)
    try:
        signal.signal(signal.SIGTERM, _stop)
    except (AttributeError, ValueError):
        pass

    log.info("cclean daemon started (pid %s)", os.getpid())
    try:
        while not stop["flag"]:
            cfg = config.load()  # re-read each cycle so edits apply without restart
            try:
                tick(cfg, log, dry=dry)
            except Exception:
                log.exception("check failed")
            if once:
                break
            deadline = time.time() + max(1, int(cfg["check_interval_minutes"])) * 60
            while not stop["flag"] and time.time() < deadline:
                time.sleep(1)
    finally:
        if not once:
            try:
                config.PID_FILE.unlink()
            except OSError:
                pass
        log.info("cclean daemon stopped")
    return 0
