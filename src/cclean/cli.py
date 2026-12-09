"""Command line entry point."""
import argparse
import json
import sys

from . import __version__, config, daemon, service
from .core import (CACHES, cache_info, clean_cache, disk_anchor, disk_usage,
                   find_junk, human, remove_dir)


def _disk_report():
    u = disk_usage()
    pct = u.used / u.total * 100
    filled = int(30 * pct / 100)
    print(f"\nDisk ({disk_anchor()})")
    print(f"  [{'#' * filled}{'.' * (30 - filled)}] {pct:.0f}% used")
    print(f"  Total {human(u.total)} | Used {human(u.used)} | Free {human(u.free)}\n")


def _table(rows):
    print(f"  {'#':>2}  {'name':<8} {'size':>10}  description")
    print("  " + "-" * 62)
    for i, (key, desc, size, ok) in enumerate(rows, 1):
        s = "not found" if not ok else "(command)" if size is None else human(size)
        print(f"  {i:>2}  {key:<8} {s:>10}  {desc}")
    print("  " + "-" * 62)
    print(f"      {'total':<8} {human(sum(r[2] or 0 for r in rows)):>10}\n")


def cmd_status(_a):
    _disk_report()
    _table(cache_info())
    pid = daemon.running_pid()
    print(f"  Background daemon: {'running (pid %s)' % pid if pid else 'not running'}")
    print(f"  Starts at login:   {'yes' if service.installed() else 'no  (run: cclean install)'}")
    print(f"  Config: {config.CONFIG_FILE}\n  Log:    {config.LOG_FILE}\n")


def cmd_clean(a):
    rows = cache_info()
    keys = [r[0] for r in rows]
    if a.all:
        chosen = [r[0] for r in rows if r[3]]
    elif a.names:
        bad = [n for n in a.names if n not in CACHES]
        if bad:
            sys.exit(f"Unknown cache(s): {', '.join(bad)}. Known: {', '.join(keys)}")
        chosen = a.names
    else:
        _disk_report()
        _table(rows)
        ans = input("Delete which? numbers like 1,3 | a = all | q = quit: ").strip().lower()
        if ans in ("", "q"):
            return
        if ans == "a":
            chosen = [r[0] for r in rows if r[3]]
        else:
            try:
                chosen = [keys[int(x) - 1] for x in ans.replace(" ", "").split(",") if x]
            except (ValueError, IndexError):
                sys.exit("Invalid selection.")
    if not chosen:
        print("Nothing to clean.")
        return
    if not a.yes and not a.dry_run:
        if input(f"Clear: {', '.join(chosen)}. Continue? [y/N] ").strip().lower() != "y":
            print("Cancelled.")
            return
    total = sum(clean_cache(k, a.dry_run) for k in chosen)
    if not a.dry_run:
        print(f"\nDone. Freed about {human(total)}.")
        _disk_report()


def cmd_scan(a):
    found = find_junk(a.path, a.days)
    if not found:
        print("Nothing found.")
        return
    for p, s in found:
        print(f"  {human(s):>10}  {p}")
    print(f"\n  {len(found)} folders, {human(sum(s for _, s in found))} total (untouched {a.days}+ days)")
    if a.delete:
        if input("Delete all of the above? [y/N] ").strip().lower() != "y":
            print("Cancelled.")
            return
        print(f"Freed about {human(sum(remove_dir(p) for p, _ in found))}.")
    else:
        print("  (add --delete to remove them)")


def cmd_config(a):
    if a.init:
        print("Created default config." if config.init() else "Config already exists.")
    print(f"Config file: {config.CONFIG_FILE}")
    if not a.path:
        print(json.dumps(config.load(), indent=2))


def cmd_logs(a):
    try:
        lines = config.LOG_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        sys.exit("No log yet. Start the daemon first: cclean start")
    print("\n".join(lines[-a.n:]))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cclean", description="Watch disk space and clear dev caches.")
    ap.add_argument("--version", action="version", version=f"cclean {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("status", help="disk space, cache sizes, daemon state")

    c = sub.add_parser("clean", help="delete caches now")
    c.add_argument("names", nargs="*", help="e.g. npm pip cargo")
    c.add_argument("--all", action="store_true")
    c.add_argument("-y", "--yes", action="store_true")
    c.add_argument("-n", "--dry-run", action="store_true")

    s = sub.add_parser("scan", help="find old node_modules/target/etc")
    s.add_argument("path")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--delete", action="store_true")

    d = sub.add_parser("daemon", help="run the watcher in the foreground (what the service runs)")
    d.add_argument("--once", action="store_true", help="run one check and exit")
    d.add_argument("--dry-run", action="store_true", help="log what would be deleted")

    sub.add_parser("install", help="start automatically at login, and start now")
    sub.add_parser("uninstall", help="remove the login entry and stop the daemon")
    sub.add_parser("start", help="start the daemon in the background now")
    sub.add_parser("stop", help="stop the background daemon")

    cf = sub.add_parser("config", help="show config (--init to create it)")
    cf.add_argument("--init", action="store_true")
    cf.add_argument("--path", action="store_true", help="only print the file location")

    lg = sub.add_parser("logs", help="show recent daemon log lines")
    lg.add_argument("-n", type=int, default=30)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "daemon":
            sys.exit(daemon.run(once=a.once, dry=a.dry_run, console=sys.stdout.isatty()))
        {"status": cmd_status, "clean": cmd_clean, "scan": cmd_scan,
         "install": lambda _: service.install(), "uninstall": lambda _: service.uninstall(),
         "start": lambda _: service.start(), "stop": lambda _: service.stop(),
         "config": cmd_config, "logs": cmd_logs}.get(a.cmd, cmd_status)(a)
    except KeyboardInterrupt:
        print("\nInterrupted.")
