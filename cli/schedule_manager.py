#!/usr/bin/env python3
"""
Daily LaunchAgent schedule management shared by the CLI, TUI and GUI.

Reads/writes schedule settings in the user's settings, reports launchd state,
and reloads/unloads the daily maintenance LaunchAgent.
"""

import os
import subprocess
import sys

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import user_settings  # noqa: E402

WORKSPACE_DIR = os.path.dirname(CLI_DIR)
LAUNCHAGENT_LABEL = "io.bushel.maintenance"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LAUNCHAGENT_LABEL}.plist")
DAEMON_LOG_CANDIDATES = (
    os.path.expanduser("~/Library/Logs/bushel/daily-cleanup.log"),
    os.path.expanduser("~/Library/Logs/mac-os-setup/daily-cleanup.log"),
)


def get_current_schedule(vars_file=None):
    """Return (hour, minute, cleanup_enabled, updates_enabled) (defaults plus user settings)."""
    values = user_settings.load(vars_file)

    def number(name, default):
        return values[name] if type(values.get(name)) is int else default

    def flag(name):
        return values[name] if isinstance(values.get(name), bool) else True

    return (
        number("schedule_daily_hour", 9),
        number("schedule_daily_minute", 0),
        flag("schedule_include_cleanup"),
        flag("schedule_include_updates"),
    )


def update_schedule_in_vars(hour=None, minute=None, cleanup_enabled=None, updates_enabled=None, vars_file=None):
    """Save schedule time and task toggles in the user's settings."""
    user_settings.save(
        {
            "schedule_daily_hour": None if hour is None else int(hour),
            "schedule_daily_minute": None if minute is None else int(minute),
            "schedule_include_cleanup": None if cleanup_enabled is None else bool(cleanup_enabled),
            "schedule_include_updates": None if updates_enabled is None else bool(updates_enabled),
        },
        vars_file,
    )


def is_launchagent_loaded():
    """Check whether launchd has the Bushel daily LaunchAgent loaded."""
    try:
        res = subprocess.run(["launchctl", "list"], capture_output=True, text=True)
        return LAUNCHAGENT_LABEL in res.stdout
    except Exception:
        return False


def parse_time_input(raw_input):
    """Parse flexible time strings like '09:30', '14:00', '9pm', '9:30 AM', '21:00'."""
    raw = str(raw_input).strip().lower()
    is_pm = "pm" in raw
    is_am = "am" in raw
    cleaned = raw.replace("am", "").replace("pm", "").strip()

    if ":" in cleaned:
        parts = cleaned.split(":")
        if len(parts) != 2:
            return None
        try:
            h = int(parts[0])
            m = int(parts[1])
        except ValueError:
            return None
    else:
        try:
            h = int(cleaned)
            m = 0
        except ValueError:
            return None

    if is_pm and h < 12:
        h += 12
    elif is_am and h == 12:
        h = 0

    if 0 <= h <= 23 and 0 <= m <= 59:
        return h, m
    return None


def format_schedule_time(hour, minute):
    """Format hour and minute into a human readable 12h & 24h string."""
    period = "AM" if hour < 12 else "PM"
    h12 = hour % 12
    if h12 == 0:
        h12 = 12
    return f"{h12}:{minute:02d} {period} ({hour:02d}:{minute:02d})"


def unload_schedule(plist_path=None):
    """Unload the LaunchAgent. Returns True if a plist existed and unload was attempted."""
    plist_path = plist_path or PLIST_PATH
    if not os.path.exists(plist_path):
        return False
    subprocess.run(["launchctl", "unload", plist_path], capture_output=True)
    return True


def get_daemon_log_path():
    """Return the first existing daily-maintenance log path, or the preferred default."""
    for candidate in DAEMON_LOG_CANDIDATES:
        if os.path.exists(candidate):
            return candidate
    return DAEMON_LOG_CANDIDATES[0]


def get_daemon_log(lines=25):
    """Return the tail of the scheduled daemon's log as a dict."""
    path = get_daemon_log_path()
    if not os.path.exists(path):
        return {"log_file": path, "exists": False, "content": "", "lines": []}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        selected = all_lines[-lines:] if lines and lines > 0 else all_lines
        return {
            "log_file": path,
            "exists": True,
            "content": "".join(selected),
            "lines": [ln.rstrip("\n") for ln in selected],
            "total_lines": len(all_lines),
        }
    except Exception as e:
        return {"log_file": path, "exists": True, "content": f"Error reading log: {e}", "lines": []}
