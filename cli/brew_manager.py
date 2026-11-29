#!/usr/bin/env python3
"""
Homebrew Auto-Update Controller
Controls automatic Homebrew updates via CLI and GUI without Ansible micromanaging
individual Homebrew package versions after initial installation.
"""

import os
import shutil
import subprocess
import sys

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import user_settings  # noqa: E402

WORKSPACE_DIR = os.path.dirname(CLI_DIR)


def get_brew_autoupdate_settings(vars_file=None):
    """Read Homebrew auto-update configuration (defaults plus user settings)."""
    settings = {
        "enabled": True,
        "interval_seconds": 86400,
        "greedy_casks": True,
        "cleanup_prune_all": True,
        "brew_installed": shutil.which("brew") is not None or os.path.exists("/opt/homebrew/bin/brew"),
        "native_autoupdate_running": False,
    }
    values = user_settings.load(vars_file)
    for key, name in (
        ("enabled", "brew_autoupdate_enabled"),
        ("greedy_casks", "update_homebrew_casks_greedy"),
        ("cleanup_prune_all", "homebrew_cleanup_prune_all"),
    ):
        if isinstance(values.get(name), bool):
            settings[key] = values[name]
    if isinstance(values.get("brew_autoupdate_interval"), int):
        settings["interval_seconds"] = values["brew_autoupdate_interval"]

    # Check if homebrew/autoupdate native launchd agent is present
    plist_autoupdate = os.path.expanduser(
        "~/Library/LaunchAgents/com.github.domt4.homebrew-autoupdate.plist"
    )
    settings["native_autoupdate_running"] = os.path.exists(plist_autoupdate)
    return settings


def update_brew_autoupdate_settings(
    enabled=None,
    interval_seconds=None,
    greedy_casks=None,
    cleanup_prune_all=None,
    configure_native_tap=False,
    vars_file=None,
):
    """
    Update Homebrew auto-update settings in the user's settings and optionally
    configure `brew autoupdate` if requested.
    """
    def flag(value):
        return None if value is None else bool(value)

    user_settings.save(
        {
            "brew_autoupdate_enabled": flag(enabled),
            "update_homebrew": flag(enabled),  # keep in step with the master toggle
            "brew_autoupdate_interval": None if interval_seconds is None else max(3600, int(interval_seconds)),
            "update_homebrew_casks_greedy": flag(greedy_casks),
            "homebrew_cleanup_prune_all": flag(cleanup_prune_all),
        },
        vars_file,
    )

    updated = get_brew_autoupdate_settings(vars_file=vars_file)

    if configure_native_tap and updated["brew_installed"]:
        try:
            if updated["enabled"]:
                subprocess.run(
                    ["brew", "tap", "homebrew/autoupdate"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                cmd = [
                    "brew",
                    "autoupdate",
                    "start",
                    str(updated["interval_seconds"]),
                    "--upgrade",
                    "--cleanup",
                ]
                if updated["greedy_casks"]:
                    cmd.append("--greedy")
                subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            else:
                subprocess.run(
                    ["brew", "autoupdate", "delete"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
        except Exception:
            pass

    return get_brew_autoupdate_settings(vars_file=vars_file)
