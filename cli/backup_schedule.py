#!/usr/bin/env python3
"""
Backup scheduling with catch-up (launchd), shared by the CLI, TUI and GUI.

The LaunchAgent ``io.bushel.backup`` fires on three triggers:

* ``StartCalendarInterval``: the configured slot (hourly / daily / weekly)
* ``RunAtLoad``: at login/boot, so a Mac that was off at the slot catches up
* ``StartInterval`` (hourly): while awake, retries runs that were missed or
  whose destination (e.g. the NAS at home) was unreachable

Every trigger runs ``bushel backup run --scheduled``, which calls ``is_due``
per destination and exits immediately when nothing is due. ``is_due`` is a pure
function so the decision table is unit-tested with fixed clocks.
"""

import os
import plistlib
import subprocess
from datetime import timedelta

import backup_config as bc

LABEL = "io.bushel.backup"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
LOG_PATH = os.path.expanduser("~/Library/Logs/bushel/backup.log")
CATCH_UP_INTERVAL = 3600
NO_CATCH_UP_WINDOW = timedelta(minutes=30)
WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)


def previous_slot(now, sch):
    """Most recent scheduled time at or before ``now`` (aware datetime)."""
    freq = sch.get("frequency", "daily")
    minute = int(sch.get("minute", 0))
    hour = int(sch.get("hour", 2))
    if freq == "hourly":
        slot = now.replace(minute=minute, second=0, microsecond=0)
        return slot if slot <= now else slot - timedelta(hours=1)
    slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if freq == "weekly":
        today = (now.weekday() + 1) % 7  # 0 = Sunday, like launchd
        slot -= timedelta(days=(today - int(sch.get("weekday", 0))) % 7)
        return slot if slot <= now else slot - timedelta(days=7)
    return slot if slot <= now else slot - timedelta(days=1)


def is_due(now, sch, dest_state, installed_at=None):
    """Should a scheduled run back up to this destination now?

    * Not due if a successful backup happened at/after the latest slot.
    * With catch_up (default): due whenever the latest slot has no success yet:
      missed because the Mac was off/asleep, or failed/unreachable earlier.
      A destination that has never been backed up is due immediately, except
      that one never even attempted waits for the first slot after the schedule
      was installed (``installed_at``). Otherwise RunAtLoad would start a backup
      the moment setup installs the schedule, racing the one setup offers.
    * Without catch_up: only due within 30 minutes after the slot, and only
      once per slot.
    """
    from backup_manager import parse_iso

    slot = previous_slot(now, sch)
    # last_finished also covers incomplete runs: retrying those every hour would not help.
    ds = dest_state or {}
    done = [t for t in (parse_iso(ds.get("last_finished")), parse_iso(ds.get("last_success"))) if t]
    last_success = max(done) if done else None
    if last_success and last_success >= slot:
        return False
    installed = parse_iso(installed_at)
    if installed and slot < installed and not last_success and not (dest_state or {}).get("last_attempt"):
        return False
    if sch.get("catch_up", True):
        return True
    last_attempt = parse_iso((dest_state or {}).get("last_attempt"))
    if last_attempt and last_attempt >= slot:
        return False
    return now - slot <= NO_CATCH_UP_WINDOW


def next_slot(now, sch):
    prev = previous_slot(now, sch)
    step = {"hourly": timedelta(hours=1), "weekly": timedelta(days=7)}.get(sch.get("frequency"), timedelta(days=1))
    return prev + step


def describe(sch):
    from schedule_manager import format_schedule_time

    hour, minute = int(sch.get("hour", 2)), int(sch.get("minute", 0))
    freq = sch.get("frequency", "daily")
    if freq == "hourly":
        text = f"Hourly at :{minute:02d}"
    elif freq == "weekly":
        text = f"Weekly on {WEEKDAYS[int(sch.get('weekday', 0))]} at {format_schedule_time(hour, minute)}"
    else:
        text = f"Daily at {format_schedule_time(hour, minute)}"
    if not sch.get("enabled", True):
        return text + " (disabled)"
    return text + (" + catch-up" if sch.get("catch_up", True) else "")


def global_launcher():
    """~/.local/bin/bushel when installed AND its active channel has the backup suite."""
    path = os.path.expanduser("~/.local/bin/bushel")
    if not os.access(path, os.X_OK):
        return None
    share = os.environ.get("BUSHEL_SHARE_DIR") or os.path.expanduser("~/.local/share/bushel")
    channel = "stable"
    try:
        with open(os.path.join(share, "active_channel"), "r", encoding="utf-8") as f:
            channel = f.read().strip() or "stable"
    except OSError:
        pass
    if not os.path.isfile(os.path.join(share, "channels", channel, "cli", "backup_manager.py")):
        return None
    return path


def bushel_launcher():
    """Prefer the installed global CLI so scheduled runs don't depend on a dev checkout."""
    return global_launcher() or os.path.join(WORKSPACE_DIR, "bushel")


def build_plist(sch, launcher=None, state_dir=None, config_dir=None):
    """Return the LaunchAgent dictionary for the backup schedule."""
    freq = sch.get("frequency", "daily")
    cal = {"Minute": int(sch.get("minute", 0))}
    if freq in ("daily", "weekly"):
        cal["Hour"] = int(sch.get("hour", 2))
    if freq == "weekly":
        cal["Weekday"] = int(sch.get("weekday", 0))
    env = {"BUSHEL_OUTPUT": "plain"}
    if state_dir:
        env["BUSHEL_STATE_DIR"] = state_dir
    if config_dir:
        env["BUSHEL_CONFIG_DIR"] = config_dir
    pl = {
        "Label": LABEL,
        "ProgramArguments": [launcher or bushel_launcher(), "backup", "run", "--scheduled"],
        "StartCalendarInterval": cal,
        "RunAtLoad": bool(sch.get("catch_up", True)),
        "StandardOutPath": LOG_PATH,
        "StandardErrorPath": LOG_PATH,
        # No ProcessType=Background / LowPriorityIO: macOS then throttles every
        # SMB call (5-6x slower per file), so a first backup could take days.
        "Nice": 10,
        "EnvironmentVariables": env,
    }
    if sch.get("catch_up", True):
        pl["StartInterval"] = CATCH_UP_INTERVAL
    return pl


def _domain():
    return f"gui/{os.getuid()}"


def is_installed():
    return os.path.exists(PLIST_PATH)


def is_loaded():
    try:
        r = subprocess.run(["launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def _bootout():
    subprocess.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"], capture_output=True, timeout=30)


def install(cfg=None):
    """Write and (re)load the LaunchAgent from the config. Disabled schedule → uninstall."""
    from state_manager import get_default_state_dir

    cfg = cfg or bc.load_config()
    sch = cfg["schedule"]
    if not sch.get("enabled", True):
        uninstall()
        return {"installed": False, "loaded": False, "description": describe(sch)}
    os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    import backup_manager as bm

    state = bm.load_state()
    state["schedule_installed_at"] = bm.now_iso()  # before loading: RunAtLoad reads it
    bm.save_state(state)
    pl = build_plist(sch, state_dir=get_default_state_dir(), config_dir=os.environ.get(bc.CONFIG_DIR_ENV))
    with open(PLIST_PATH, "wb") as f:
        plistlib.dump(pl, f)
    _bootout()
    r = subprocess.run(["launchctl", "bootstrap", _domain(), PLIST_PATH], capture_output=True, text=True, timeout=30)
    if r.returncode != 0 and not is_loaded():
        raise RuntimeError(f"launchctl bootstrap failed: {r.stderr.strip() or r.returncode}")
    return {"installed": True, "loaded": is_loaded(), "plist": PLIST_PATH, "description": describe(sch)}


def uninstall():
    existed = is_installed()
    _bootout()
    if existed:
        os.remove(PLIST_PATH)
    return existed


def read_log(lines=40):
    if not os.path.exists(LOG_PATH):
        return {"log_file": LOG_PATH, "exists": False, "content": ""}
    with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
        content = "".join(f.readlines()[-lines:])
    return {"log_file": LOG_PATH, "exists": True, "content": content}
