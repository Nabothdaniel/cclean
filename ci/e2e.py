"""End-to-end checks for an installed cclean. Stdlib only.

Usage: python ci/e2e.py <path-to-venv> <log-dir>

Everything runs against a throwaway HOME/USERPROFILE/APPDATA/LOCALAPPDATA/TEMP,
so no real user data is ever touched.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

venv, logdir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
logdir.mkdir(parents=True, exist_ok=True)
WIN, MAC = os.name == "nt", sys.platform == "darwin"
exe = venv / ("Scripts" if WIN else "bin") / ("cclean.exe" if WIN else "cclean")
assert exe.exists(), f"console script missing: {exe}"

base = Path(tempfile.mkdtemp(prefix="cclean-e2e-")).resolve()
home = base / "home"
roaming, local = home / "AppData" / "Roaming", home / "AppData" / "Local"
temp = local / "Temp"
for d in (home, roaming, local, temp):
    d.mkdir(parents=True, exist_ok=True)

env = dict(os.environ)
for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
    env.pop(k, None)
env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(roaming),
           LOCALAPPDATA=str(local), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
env["PYTHONIOENCODING"] = "utf-8"

notes = []          # facts the final report should know about
failures = []


def run(name, *args, check=True):
    r = subprocess.run([str(exe), *args], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    out = f"$ cclean {' '.join(args)}\n[exit {r.returncode}]\n{r.stdout}{r.stderr}\n"
    (logdir / f"{name}.log").write_text(out, encoding="utf-8")
    print(out)
    if check and r.returncode != 0:
        failures.append(f"{name}: exit {r.returncode}")
    return r


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


# 1. basics
r = run("version", "--version")
expect(r.stdout.strip().startswith("cclean 0."), "cclean --version prints a version")
run("status", "status")
cfgp = run("config-init", "config", "--init")
cfg_file = Path(next(l.split(": ", 1)[1] for l in cfgp.stdout.splitlines() if l.startswith("Config file:")))
expect(str(cfg_file).startswith(str(base)), f"config lives under fake home ({cfg_file})")
run("daemon-once-dry-run", "daemon", "--once", "--dry-run")

# 2. fake caches
if WIN:
    caches = [local / "npm-cache", local / "pip" / "Cache", local / "Yarn" / "Cache",
              roaming / "Code" / "Cache", home / ".cargo" / "registry" / "cache", temp]
elif MAC:
    caches = [home / ".npm" / "_cacache", home / "Library" / "Caches" / "pip",
              home / "Library" / "Caches" / "Yarn",
              home / "Library" / "Application Support" / "Code" / "Cache",
              home / ".cargo" / "registry" / "cache"]
else:
    caches = [home / ".npm" / "_cacache", home / ".cache" / "pip", home / ".cache" / "yarn",
              home / ".config" / "Code" / "Cache", home / ".cargo" / "registry" / "cache"]
# sentinels that must survive (siblings of cache folders / user data)
keep = [home / "important.txt", home / ".npm" / "keep.txt", home / ".cache" / "keep.txt"]
for c in caches:
    (c / "sub" / "deeper").mkdir(parents=True, exist_ok=True)
    (c / "a.bin").write_bytes(b"x" * 4096)
    (c / "sub" / "deeper" / "b.bin").write_bytes(b"y" * 4096)
for k in keep:
    k.parent.mkdir(parents=True, exist_ok=True)
    k.write_text("keep me")

# force the daemon to act: free-space threshold impossible to satisfy, notifications off
cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
cfg.update(min_free_gb=10 ** 9, notify=False, auto_clean=True)
cfg_file.write_text(json.dumps(cfg), encoding="utf-8")

# 3. dry run must not delete
run("daemon-dry-run-forced", "daemon", "--once", "--dry-run")
expect(all((c / "a.bin").exists() for c in caches), "dry-run left every fake cache intact")

# 4. real run empties them
run("daemon-once", "daemon", "--once")
for c in caches:
    left = list(c.iterdir()) if c.exists() else None
    expect(left == [], f"emptied (folder kept): {c.relative_to(base)}")
for k in keep:
    expect(k.exists(), f"not deleted (outside caches): {k.relative_to(base)}")

# 5. startup entry
if WIN:
    entry = roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "cclean.vbs"
elif MAC:
    entry = home / "Library" / "LaunchAgents" / "com.cclean.agent.plist"
else:
    entry = home / ".config" / "systemd" / "user" / "cclean.service"

inst = run("install", "install")          # exit code 0 expected even if service manager fails
expect(entry.exists(), f"install created {entry.relative_to(base)}")
if entry.exists():
    shutil.copy(entry, logdir / ("entry-" + entry.name))
st = run("status-after-install", "status")
expect("Starts at login:   yes" in st.stdout, "status reports 'Starts at login: yes'")
if not WIN:
    mgr = "launchctl" if MAC else "systemctl --user"
    ok = ("Installed LaunchAgent" in inst.stdout and "launchctl said" not in inst.stdout) if MAC \
        else "Installed systemd user service" in inst.stdout
    notes.append(f"{mgr} {'succeeded' if ok else 'FAILED/unavailable (treated as expected on CI)'} during install")
else:
    notes.append("Windows daemon-running after install: " +
                 ("yes" if "running (pid" in st.stdout else "no"))
un = run("uninstall", "uninstall")
expect(not entry.exists(), "uninstall removed the startup entry")
st2 = run("status-after-uninstall", "status")
expect("Starts at login:   no" in st2.stdout, "status reports 'Starts at login: no'")

# 6. collect cclean's own log
for p in base.rglob("cclean.log"):
    shutil.copy(p, logdir / "cclean-daemon.log")
(logdir / "notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
print("\nNOTES:\n" + "\n".join(notes))
shutil.rmtree(base, ignore_errors=True)
if failures:
    print("\nFAILURES:\n" + "\n".join(failures))
    sys.exit(1)
print("\nALL CHECKS PASSED")
