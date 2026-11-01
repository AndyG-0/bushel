#!/usr/bin/env python3
"""
Homebrew Auto-Update Controller
Controls automatic Homebrew updates via CLI and GUI without Ansible micromanaging
individual Homebrew package versions after initial installation.
"""

import os
import re
import shutil
import subprocess

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")


def get_brew_autoupdate_settings(vars_file=None):
    """Read Homebrew auto-update configuration from group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    settings = {
        "enabled": True,
        "interval_seconds": 86400,
        "greedy_casks": True,
        "cleanup_prune_all": True,
        "brew_installed": shutil.which("brew") is not None or os.path.exists("/opt/homebrew/bin/brew"),
        "native_autoupdate_running": False,
    }
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                content = f.read()

            en_m = re.search(r"brew_autoupdate_enabled:\s*(true|false)", content, re.IGNORECASE)
            int_m = re.search(r"brew_autoupdate_interval:\s*(\d+)", content)
            gr_m = re.search(r"update_homebrew_casks_greedy:\s*(true|false)", content, re.IGNORECASE)
            cl_m = re.search(r"homebrew_cleanup_prune_all:\s*(true|false)", content, re.IGNORECASE)

            if en_m:
                settings["enabled"] = en_m.group(1).lower() == "true"
            if int_m:
                settings["interval_seconds"] = int(int_m.group(1))
            if gr_m:
                settings["greedy_casks"] = gr_m.group(1).lower() == "true"
            if cl_m:
                settings["cleanup_prune_all"] = cl_m.group(1).lower() == "true"
        except Exception:
            pass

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
    Update Homebrew auto-update settings in group_vars/all.yml and optionally
    configure `brew autoupdate` if requested.
    """
    target_file = vars_file or VARS_FILE
    if os.path.exists(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            content = f.read()

        if enabled is not None:
            val = "true" if enabled else "false"
            if re.search(r"brew_autoupdate_enabled:\s*(true|false)", content, re.IGNORECASE):
                content = re.sub(
                    r"brew_autoupdate_enabled:\s*(true|false)",
                    f"brew_autoupdate_enabled: {val}",
                    content,
                    flags=re.IGNORECASE,
                )
            else:
                content += f"\nbrew_autoupdate_enabled: {val}\n"

            # Keep update_homebrew synchronized
            if re.search(r"update_homebrew:\s*(true|false)", content, re.IGNORECASE):
                content = re.sub(
                    r"update_homebrew:\s*(true|false)",
                    f"update_homebrew: {val}",
                    content,
                    flags=re.IGNORECASE,
                )

        if interval_seconds is not None:
            interval_seconds = max(3600, int(interval_seconds))
            if re.search(r"brew_autoupdate_interval:\s*\d+", content):
                content = re.sub(
                    r"brew_autoupdate_interval:\s*\d+",
                    f"brew_autoupdate_interval: {interval_seconds}",
                    content,
                )
            else:
                content += f"\nbrew_autoupdate_interval: {interval_seconds}\n"

        if greedy_casks is not None:
            val = "true" if greedy_casks else "false"
            if re.search(r"update_homebrew_casks_greedy:\s*(true|false)", content, re.IGNORECASE):
                content = re.sub(
                    r"update_homebrew_casks_greedy:\s*(true|false)",
                    f"update_homebrew_casks_greedy: {val}",
                    content,
                    flags=re.IGNORECASE,
                )
            else:
                content += f"\nupdate_homebrew_casks_greedy: {val}\n"

        if cleanup_prune_all is not None:
            val = "true" if cleanup_prune_all else "false"
            if re.search(r"homebrew_cleanup_prune_all:\s*(true|false)", content, re.IGNORECASE):
                content = re.sub(
                    r"homebrew_cleanup_prune_all:\s*(true|false)",
                    f"homebrew_cleanup_prune_all: {val}",
                    content,
                    flags=re.IGNORECASE,
                )
            else:
                content += f"\nhomebrew_cleanup_prune_all: {val}\n"

        with open(target_file, "w", encoding="utf-8") as f:
            f.write(content)

    updated = get_brew_autoupdate_settings(vars_file=target_file)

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

    return get_brew_autoupdate_settings(vars_file=target_file)
