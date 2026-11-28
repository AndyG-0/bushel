#!/usr/bin/env python3
"""
Release Channel & GitHub Auto-Pull Manager
Supports edge, test, and stable release channels controlled via a JSON manifest
hosted on GitHub Pages (with local fallback), and manages isolated channel directories
under ~/.local/share/bushel/channels/<channel> for global installs.
"""

import os
import re
import json
import shutil
import subprocess
import urllib.error
import urllib.request

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")
LOCAL_CHANNELS_FILE = os.path.join(WORKSPACE_DIR, "channels", "channels.json")

VALID_CHANNELS = ("stable", "test", "edge")


def _get_bushel_share_dir():
    return os.path.expanduser(os.environ.get("BUSHEL_SHARE_DIR", "~/.local/share/bushel"))


def get_active_channel_file():
    return os.path.join(_get_bushel_share_dir(), "active_channel")


def get_channel_install_dir(channel):
    return os.path.join(_get_bushel_share_dir(), "channels", channel)


def is_global_environment(workspace_dir=None):
    env_override = os.environ.get("BUSHEL_ENV", "").strip().lower()
    if env_override in ("global", "local"):
        return env_override == "global"
    ws = os.path.realpath(workspace_dir or WORKSPACE_DIR)
    ch_root = os.path.realpath(os.path.join(_get_bushel_share_dir(), "channels"))
    return ws.startswith(ch_root + os.sep) or ws == ch_root


def ensure_channel_directory(channel, source_dir=None):
    """
    Ensure ~/.local/share/bushel/channels/<channel> is populated when switching channels in global mode.
    """
    if channel not in VALID_CHANNELS:
        raise ValueError(f"Invalid channel '{channel}'. Must be one of: {', '.join(VALID_CHANNELS)}")

    src = os.path.abspath(source_dir or WORKSPACE_DIR)
    dest = os.path.abspath(get_channel_install_dir(channel))
    if os.path.realpath(src) == os.path.realpath(dest):
        return dest

    if not os.path.exists(os.path.join(dest, "bushel")):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.exists(dest):
            shutil.rmtree(dest)
        shutil.copytree(
            src,
            dest,
            ignore=shutil.ignore_patterns(".bushel", "__pycache__", "*.pyc", ".DS_Store"),
        )
        dest_vars = os.path.join(dest, "group_vars", "all.yml")
        if os.path.exists(dest_vars):
            update_channel_settings(channel=channel, vars_file=dest_vars)
    return dest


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

    # In global mode (without an explicit vars_file override), also check active_channel pointer
    if vars_file is None and is_global_environment():
        active_file = get_active_channel_file()
        if os.path.exists(active_file):
            try:
                with open(active_file, "r", encoding="utf-8") as f:
                    ch_val = f.read().strip()
                if ch_val in VALID_CHANNELS:
                    settings["channel"] = ch_val
            except Exception:
                pass
    return settings


def update_channel_settings(channel=None, auto_pull=None, rerun_playbook=None, vars_file=None):
    """Update release_channel, schedule_auto_pull, or schedule_rerun_playbook in group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    if channel is not None and channel not in VALID_CHANNELS:
        raise ValueError(f"Invalid channel '{channel}'. Must be one of: {', '.join(VALID_CHANNELS)}")

    if os.path.exists(target_file):
        with open(target_file, "r", encoding="utf-8") as f:
            content = f.read()

        if channel is not None:
            if re.search(r"release_channel:\s*.*", content):
                content = re.sub(
                    r'release_channel:\s*["\']?[a-zA-Z0-9_-]+["\']?',
                    f'release_channel: "{channel}"',
                    content,
                )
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

    # If operating in global installed mode (no custom vars_file), update active_channel pointer
    # and ensure the target channel's isolated directory exists.
    if vars_file is None and channel is not None and is_global_environment():
        ch_dir = ensure_channel_directory(channel, source_dir=WORKSPACE_DIR)
        ch_vars = os.path.join(ch_dir, "group_vars", "all.yml")
        if os.path.exists(ch_vars) and os.path.abspath(ch_vars) != os.path.abspath(target_file):
            update_channel_settings(
                channel=channel,
                auto_pull=auto_pull,
                rerun_playbook=rerun_playbook,
                vars_file=ch_vars,
            )
        active_file = get_active_channel_file()
        os.makedirs(os.path.dirname(active_file), exist_ok=True)
        with open(active_file, "w", encoding="utf-8") as f:
            f.write(f"{channel}\n")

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
        req = urllib.request.Request(url, headers={"User-Agent": "bushel-cli/1.0"})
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


def get_current_git_info(repo_dir=None):
    """Return current git commit, branch, and tag in the target workspace."""
    target_dir = repo_dir or WORKSPACE_DIR
    info = {"commit": "unknown", "branch": "unknown", "tag": None, "dirty": False}
    try:
        c_res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=target_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if c_res.returncode == 0:
            info["commit"] = c_res.stdout.strip()

        b_res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=target_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if b_res.returncode == 0:
            info["branch"] = b_res.stdout.strip()

        t_res = subprocess.run(
            ["git", "describe", "--tags", "--exact-match"],
            cwd=target_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if t_res.returncode == 0:
            info["tag"] = t_res.stdout.strip()

        s_res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=target_dir,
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
    """Return comprehensive status for the active channel, available channels, environment, and git state."""
    settings = get_channel_settings(vars_file=vars_file)
    manifest = fetch_channels_manifest(settings["manifest_url"])
    channels_map = manifest.get("channels", {})
    active_ch = settings["channel"]
    target_info = channels_map.get(active_ch, {"tag": "unknown", "description": ""})
    global_mode = is_global_environment()
    active_workspace = get_channel_install_dir(active_ch) if (global_mode and vars_file is None) else WORKSPACE_DIR
    git_info = get_current_git_info(
        repo_dir=active_workspace if os.path.exists(active_workspace) else WORKSPACE_DIR
    )

    return {
        "active_channel": active_ch,
        "target_tag": target_info.get("tag"),
        "channel_description": target_info.get("description", ""),
        "manifest_url": settings["manifest_url"],
        "manifest_source": manifest.get("_source", "unknown"),
        "auto_pull": settings["auto_pull"],
        "rerun_playbook": settings["rerun_playbook"],
        "environment": "global" if global_mode else "local",
        "workspace_dir": active_workspace,
        "available_channels": channels_map,
        "git": git_info,
    }


def sync_channel(channel=None, rerun_playbook=False, dry_run=False, vars_file=None):
    """
    Synchronize target workspace (or isolated channel folder in global mode) with the target Git tag
    for the specified or active channel, and optionally rerun the setup playbook.
    """
    if channel:
        update_channel_settings(channel=channel, vars_file=vars_file)

    status = get_channel_status(vars_file=vars_file)
    active_channel = status["active_channel"]
    target_tag = status["target_tag"]
    target_dir = status.get("workspace_dir", WORKSPACE_DIR)
    if not os.path.exists(target_dir):
        target_dir = WORKSPACE_DIR

    steps = []
    synced = False

    if dry_run:
        steps.append(
            f"[DRY-RUN] Would fetch tags from origin and checkout tag '{target_tag}' "
            f"for channel '{active_channel}' in {target_dir}."
        )
        synced = True
    else:
        try:
            fetch_res = subprocess.run(
                ["git", "fetch", "--tags", "--quiet"],
                cwd=target_dir,
                capture_output=True,
                text=True,
                timeout=20,
            )
            steps.append(f"git fetch --tags (rc={fetch_res.returncode})")

            # Check if target_tag exists in git tags
            tag_check = subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"refs/tags/{target_tag}"],
                cwd=target_dir,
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
                        cwd=target_dir,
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
                    cwd=target_dir,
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
        "workspace_dir": target_dir,
        "synced": synced,
        "steps": steps,
        "playbook_run": playbook_run,
    }
