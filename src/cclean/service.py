"""Install / remove the run-at-login entry and start/stop the daemon."""
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from . import config
from .daemon import pid_alive, running_pid

HOME = config.HOME
LABEL = "com.cclean.agent"

WIN_STARTUP = (Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
               / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "cclean.vbs")
MAC_PLIST = HOME / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LINUX_UNIT = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "systemd" / "user" / "cclean.service"


def _python():
    """Interpreter used to launch the daemon (no console window on Windows)."""
    exe = Path(sys.executable)
    if config.IS_WIN:
        pyw = exe.with_name("pythonw.exe")
        if pyw.exists():
            return str(pyw)
    return str(exe)


def _run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except FileNotFoundError:
        return False, f"{cmd[0]} not found"


def installed():
    return (WIN_STARTUP.exists() if config.IS_WIN
            else MAC_PLIST.exists() if config.IS_MAC
            else LINUX_UNIT.exists())


def install():
    py = _python()
    config.init()
    config.state_dir().mkdir(parents=True, exist_ok=True)

    if config.IS_WIN:
        cmd = f'"{py}" -m cclean daemon'
        vbs = 'CreateObject("Wscript.Shell").Run "' + cmd.replace('"', '""') + '", 0, False\n'
        WIN_STARTUP.parent.mkdir(parents=True, exist_ok=True)
        WIN_STARTUP.write_text(vbs, encoding="utf-8")
        print(f"Added to Windows Startup: {WIN_STARTUP}")
        start()

    elif config.IS_MAC:
        plist = {
            "Label": LABEL,
            "ProgramArguments": [py, "-m", "cclean", "daemon"],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ProcessType": "Background",
        }
        MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
        with open(MAC_PLIST, "wb") as f:
            plistlib.dump(plist, f)
        _run(["launchctl", "unload", str(MAC_PLIST)])
        ok, out = _run(["launchctl", "load", "-w", str(MAC_PLIST)])
        print(f"Installed LaunchAgent: {MAC_PLIST}" + ("" if ok else f"\n  launchctl said: {out}"))

    else:
        LINUX_UNIT.parent.mkdir(parents=True, exist_ok=True)
        LINUX_UNIT.write_text(
            "[Unit]\nDescription=cclean disk-space watcher\n\n"
            f"[Service]\nExecStart={py} -m cclean daemon\nRestart=on-failure\n\n"
            "[Install]\nWantedBy=default.target\n"
        )
        _run(["systemctl", "--user", "daemon-reload"])
        ok, out = _run(["systemctl", "--user", "enable", "--now", "cclean.service"])
        if ok:
            print(f"Installed systemd user service: {LINUX_UNIT}")
            print("Tip: run `loginctl enable-linger $USER` if you want it to start at boot, before you log in.")
        else:
            print(f"Wrote {LINUX_UNIT} but could not enable it: {out}")
            print("Without systemd, add `cclean start` to your login script instead.")


def uninstall():
    stop()
    if config.IS_WIN:
        WIN_STARTUP.unlink(missing_ok=True)
    elif config.IS_MAC:
        _run(["launchctl", "unload", str(MAC_PLIST)])
        MAC_PLIST.unlink(missing_ok=True)
    else:
        _run(["systemctl", "--user", "disable", "--now", "cclean.service"])
        LINUX_UNIT.unlink(missing_ok=True)
        _run(["systemctl", "--user", "daemon-reload"])
    print("Startup entry removed and daemon stopped.")


def start():
    """Start the daemon now (detached from this terminal)."""
    if running_pid():
        print(f"Already running (pid {running_pid()}).")
        return
    if not config.IS_WIN and installed():
        if config.IS_MAC:
            _run(["launchctl", "load", "-w", str(MAC_PLIST)])
        else:
            _run(["systemctl", "--user", "start", "cclean.service"])
        print("Started via the service manager.")
        return
    cmd = [_python(), "-m", "cclean", "daemon"]
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if config.IS_WIN:
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
    print("Daemon started in the background.")


def stop():
    if not config.IS_WIN and installed():
        if config.IS_MAC:
            _run(["launchctl", "unload", str(MAC_PLIST)])
        else:
            _run(["systemctl", "--user", "stop", "cclean.service"])
    pid = running_pid()
    if pid:
        if config.IS_WIN:
            _run(["taskkill", "/PID", str(pid), "/F"])
        else:
            import signal
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        print(f"Stopped daemon (pid {pid}).")
    else:
        print("Daemon was not running.")
