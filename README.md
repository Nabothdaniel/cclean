# cclean

A small background tool that watches your disk space and clears dev caches
(npm, pip, cargo, go, VS Code, ...) before they eat your storage. No dependencies.

## Install

```
pipx install .          # recommended (or: pip install .)
cclean install          # start at login + start now
```

Works on Windows (Startup folder), macOS (LaunchAgent) and Linux (systemd user service).

## Everyday commands

```
cclean status           # disk space, cache sizes, is the daemon running
cclean clean            # pick caches to delete from a list
cclean clean npm pip    # delete specific caches
cclean clean --all -y   # delete everything, no prompt
cclean scan ~/projects --days 30 --delete   # old node_modules / target / .next
cclean logs             # what the daemon did
cclean stop | start | uninstall
```

## How the daemon decides

Every `check_interval_minutes` it checks two things:

1. free space on your main drive is below `min_free_gb`, or
2. the configured caches together exceed `max_cache_gb`.

If either is true it clears the caches listed in `config.json`, then notifies you.
Edit the config any time, changes are picked up on the next cycle.
`cclean config --init` creates it; `cclean config --path` shows where it lives.

| key | default | meaning |
|---|---|---|
| check_interval_minutes | 60 | how often to check |
| min_free_gb | 20 | clean when free space drops below this |
| max_cache_gb | 5 | clean when caches exceed this |
| auto_clean | true | false = only notify, never delete |
| caches | npm, yarn, pnpm, pip, cargo, go, vscode, temp | what it may clear |
| scan_paths | [] | project folders to scan for old build junk |
| scan_days | 30 | "old" means untouched this many days |
| scan_auto_delete | false | opt in to auto-deleting old node_modules etc. |
| notify | true | desktop notification after a cleanup |

`gradle` and `docker` are not in the default list: clearing them while a build is
running can break it. Add them to `caches` if you want them cleaned.

Try it safely first: `cclean daemon --once --dry-run`.
