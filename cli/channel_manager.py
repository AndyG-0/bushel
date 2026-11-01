#!/usr/bin/env python3
"""
Release Channel & GitHub Auto-Pull Manager
Supports edge, test, and stable release channels controlled via a JSON manifest
hosted on GitHub Pages (with local fallback), and manages scheduled auto-pull + playbook rerun.
"""

import os
import re
import json
import subprocess
import urllib.error
import urllib.request

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")
LOCAL_CHANNELS_FILE = os.path.join(WORKSPACE_DIR, "channels", "channels.json")

VALID_CHANNELS = ("stable", "test", "edge")


def get_channel_settings(vars_file=None):
    """Read current channel, manifest URL, and auto-pull/rerun flags from group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    settings = {
        "channel": "stable",
        "manifest_url": "https://andyg-0.github.io/bushel/channels.json",
        "auto_pull": True,
        "rerun_playbook": True,
    }
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                content = f.read()
            ch_m = re.search(r'release_channel:\s*["\']?([a-zA-Z0-9_-]+)["\']?', content)
            url_m = re.search(r'channels_manifest_url:\s*["\']?([^\s"\']+)["\']?', content)
            ap_m = re.search(r"schedule_auto_pull:\s*(true|false)", content, re.IGNORECASE)
            rr_m = re.search(r"schedule_rerun_playbook:\s*(true|false)", content, re.IGNORECASE)

            if ch_m and ch_m.group(1) in VALID_CHANNELS:
                settings["channel"] = ch_m.group(1)
            if url_m:
                settings["manifest_url"] = url_m.group(1)
            if ap_m:
                settings["auto_pull"] = ap_m.group(1).lower() == "true"
            if rr_m:
                settings["rerun_playbook"] = rr_m.group(1).lower() == "true"
        except Exception:
            pass
    return settings


def update_channel_settings(channel=None, auto_pull=None, rerun_playbook=None, vars_file=None):
    """Update release_channel, schedule_auto_pull, or schedule_rerun_playbook in group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    if channel is not None and channel not in VALID_CHANNELS:
        raise ValueError(f"Invalid channel '{channel}'. Must be one of: {', '.join(VALID_CHANNELS)}")

    if not os.path.exists(target_file):
        return get_channel_settings(vars_file=target_file)

    with open(target_file, "r", encoding="utf-8") as f:
        content = f.read()

    if channel is not None:
        if re.search(r"release_channel:\s*.*", content):
            content = re.sub(r'release_channel:\s*["\']?[a-zA-Z0-9_-]+["\']?', f'release_channel: "{channel}"', content)
        else:
            content += f'\nrelease_channel: "{channel}"\n'

    if auto_pull is not None:
        val = "true" if auto_pull else "false"
        if re.search(r"schedule_auto_pull:\s*(true|false)", content, re.IGNORECASE):
            content = re.sub(
                r"schedule_auto_pull:\s*(true|false)",
                f"schedule_auto_pull: {val}",
                content,
                flags=re.IGNORECASE,
            )
        else:
            content += f"\nschedule_auto_pull: {val}\n"

    if rerun_playbook is not None:
        val = "true" if rerun_playbook else "false"
        if re.search(r"schedule_rerun_playbook:\s*(true|false)", content, re.IGNORECASE):
            content = re.sub(
                r"schedule_rerun_playbook:\s*(true|false)",
                f"schedule_rerun_playbook: {val}",
                content,
                flags=re.IGNORECASE,
            )
        else:
            content += f"\nschedule_rerun_playbook: {val}\n"

    with open(target_file, "w", encoding="utf-8") as f:
        f.write(content)

    return get_channel_settings(vars_file=target_file)


def fetch_channels_manifest(manifest_url=None, timeout=5):
    """
    Fetch channels.json from GitHub Pages (manifest_url).
    Falls back to local channels/channels.json if remote is unreachable or in offline/CI mode.
    """
    settings = get_channel_settings()
    url = manifest_url or settings["manifest_url"]
    source = "remote"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "mac-os-setup-cli/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw)
            if "channels" in data:
                data["_source"] = source
                return data
    except urllib.error.HTTPError as e:
        e.close()
    except Exception:
        pass

    # Fallback to local channels/channels.json
    if os.path.exists(LOCAL_CHANNELS_FILE):
        try:
            with open(LOCAL_CHANNELS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                data["_source"] = "local_fallback"
                return data
        except Exception:
            pass

    return {
        "schema_version": 1,
        "_source": "builtin_default",
        "channels": {
            "stable": {"tag": "v1.0.0", "description": "Stable release channel"},
            "test": {"tag": "v1.1.0-rc.1", "description": "Test release channel"},
            "edge": {"tag": "v1.1.0-edge", "description": "Edge release channel"},
        },
    }


def get_current_git_info():
    """Return current git commit, branch, and tag in the workspace."""
    info = {"commit": "unknown", "branch": "unknown", "tag": None, "dirty": False}
    try:
        c_res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=WORKSPACE_DIR,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if c_res.returncode == 0:
            info["commit"] = c_res.stdout.strip()

        b_res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=WORKSPACE_DIR,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if b_res.returncode == 0:
            info["branch"] = b_res.stdout.strip()

        t_res = subprocess.run(
            ["git", "describe", "--tags", "--exact-match"],
            cwd=WORKSPACE_DIR,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if t_res.returncode == 0:
            info["tag"] = t_res.stdout.strip()

        s_res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=WORKSPACE_DIR,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if s_res.returncode == 0:
            info["dirty"] = bool(s_res.stdout.strip())
    except Exception:
        pass
    return info


def get_channel_status(vars_file=None):
    """Return comprehensive status for the active channel, available channels, and git state."""
    settings = get_channel_settings(vars_file=vars_file)
    manifest = fetch_channels_manifest(settings["manifest_url"])
    channels_map = manifest.get("channels", {})
    active_ch = settings["channel"]
    target_info = channels_map.get(active_ch, {"tag": "unknown", "description": ""})
    git_info = get_current_git_info()

    return {
        "active_channel": active_ch,
        "target_tag": target_info.get("tag"),
        "channel_description": target_info.get("description", ""),
        "manifest_url": settings["manifest_url"],
        "manifest_source": manifest.get("_source", "unknown"),
        "auto_pull": settings["auto_pull"],
        "rerun_playbook": settings["rerun_playbook"],
        "available_channels": channels_map,
        "git": git_info,
    }


def sync_channel(channel=None, rerun_playbook=False, dry_run=False, vars_file=None):
    """
    Synchronize local workspace with the target Git tag for the specified or active channel,
    and optionally rerun the setup playbook.
    """
    if channel:
        update_channel_settings(channel=channel, vars_file=vars_file)

    status = get_channel_status(vars_file=vars_file)
    active_channel = status["active_channel"]
    target_tag = status["target_tag"]

    steps = []
    synced = False

    if dry_run:
        steps.append(f"[DRY-RUN] Would fetch tags from origin and checkout tag '{target_tag}' for channel '{active_channel}'.")
        synced = True
    else:
        try:
            fetch_res = subprocess.run(
                ["git", "fetch", "--tags", "--quiet"],
                cwd=WORKSPACE_DIR,
                capture_output=True,
                text=True,
                timeout=20,
            )
            steps.append(f"git fetch --tags (rc={fetch_res.returncode})")

            # Check if target_tag exists in git tags
            tag_check = subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"refs/tags/{target_tag}"],
                cwd=WORKSPACE_DIR,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if tag_check.returncode == 0:
                if status["git"]["dirty"]:
                    steps.append(f"Workspace has uncommitted changes; skipping checkout of tag '{target_tag}'.")
                else:
                    co_res = subprocess.run(
                        ["git", "checkout", target_tag],
                        cwd=WORKSPACE_DIR,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    synced = co_res.returncode == 0
                    steps.append(f"Checked out tag '{target_tag}' (rc={co_res.returncode})")
            else:
                # Fallback to git pull --ff-only on current branch if tag is not yet pushed
                pull_res = subprocess.run(
                    ["git", "pull", "--ff-only"],
                    cwd=WORKSPACE_DIR,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                synced = pull_res.returncode == 0
                steps.append(f"Tag '{target_tag}' not found locally; ran git pull --ff-only (rc={pull_res.returncode})")
        except Exception as e:
            steps.append(f"Git sync warning: {e}")

    playbook_run = None
    if rerun_playbook:
        from state_manager import execute_playbook

        playbook_run = execute_playbook(
            "setup.yml",
            dry_run=dry_run,
            stream_output=True,
            channel=active_channel,
        )
        steps.append(f"Executed setup.yml (status={playbook_run['status']})")

    return {
        "channel": active_channel,
        "target_tag": target_tag,
        "synced": synced,
        "steps": steps,
        "playbook_run": playbook_run,
    }
