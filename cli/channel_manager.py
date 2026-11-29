#!/usr/bin/env python3
"""
Release Channel & GitHub Auto-Pull Manager
Supports edge, test, and stable release channels controlled via a JSON manifest
hosted on GitHub Pages (with local fallback), and manages isolated channel directories
under ~/.local/share/bushel/channels/<channel> for global installs.
"""

import os
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import user_settings  # noqa: E402

WORKSPACE_DIR = os.path.dirname(CLI_DIR)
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
    return dest


def get_channel_settings(vars_file=None):
    """Read the channel, manifest URL and auto-pull/rerun flags (defaults plus user settings)."""
    values = user_settings.load(vars_file)
    channel = values.get("release_channel")
    settings = {
        "channel": channel if channel in VALID_CHANNELS else "stable",
        "manifest_url": values.get("channels_manifest_url") or "https://andyg-0.github.io/bushel/channels.json",
        "auto_pull": bool(values.get("schedule_auto_pull", True)),
        "rerun_playbook": bool(values.get("schedule_rerun_playbook", True)),
    }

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
    """Save the release channel, auto-pull or rerun flags in the user's settings."""
    if channel is not None and channel not in VALID_CHANNELS:
        raise ValueError(f"Invalid channel '{channel}'. Must be one of: {', '.join(VALID_CHANNELS)}")

    # In global installed mode, make sure the target channel's isolated directory exists first
    if vars_file is None and channel is not None and is_global_environment():
        ensure_channel_directory(channel, source_dir=WORKSPACE_DIR)

    user_settings.save(
        {
            "release_channel": channel,
            "schedule_auto_pull": None if auto_pull is None else bool(auto_pull),
            "schedule_rerun_playbook": None if rerun_playbook is None else bool(rerun_playbook),
        },
        vars_file,
    )

    if vars_file is None and channel is not None and is_global_environment():
        active_file = get_active_channel_file()
        os.makedirs(os.path.dirname(active_file), exist_ok=True)
        with open(active_file, "w", encoding="utf-8") as f:
            f.write(f"{channel}\n")

    return get_channel_settings(vars_file=vars_file)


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
            "stable": {"tag": "v1.1.0", "description": "Stable release channel"},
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


def _last_line(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else "unknown error"


def get_changed_files(repo_dir):
    """Tracked files with local changes. Untracked files don't block a checkout."""
    res = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=repo_dir, capture_output=True, text=True, timeout=15,
    )
    if res.returncode != 0:
        raise RuntimeError(_last_line(res.stderr))
    return [ln[3:] for ln in res.stdout.splitlines() if ln.strip()]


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
    error = None

    if dry_run:
        steps.append(
            f"[DRY-RUN] Would fetch tags from origin and checkout tag '{target_tag}' "
            f"for channel '{active_channel}' in {target_dir}."
        )
        synced = True
    else:
        try:
            # Older versions saved settings into the tracked all.yml, which blocks every update
            if vars_file is None and is_global_environment():
                migrated = user_settings.migrate_checkout(target_dir)
                if migrated:
                    names = ", ".join(sorted(migrated["moved"])) or "nothing to keep"
                    steps.append(f"Moved your settings to {user_settings.settings_path()} ({names}); "
                                 f"old file kept at {migrated['kept']}")

            fetch_res = subprocess.run(
                ["git", "fetch", "--tags", "--quiet"],
                cwd=target_dir,
                capture_output=True,
                text=True,
                timeout=60,
            )
            steps.append(f"git fetch --tags (rc={fetch_res.returncode})")
            if fetch_res.returncode != 0:
                error = f"Could not fetch updates: {_last_line(fetch_res.stderr)}"

            # Check if target_tag exists in git tags
            tag_check = subprocess.run(
                ["git", "rev-parse", "-q", "--verify", f"refs/tags/{target_tag}"],
                cwd=target_dir,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if error:
                pass
            elif tag_check.returncode == 0:
                changed = get_changed_files(target_dir)
                if changed:
                    shown = ", ".join(changed[:3]) + (f" and {len(changed) - 3} more" if len(changed) > 3 else "")
                    error = (f"Not updated to '{target_tag}': {target_dir} has local changes ({shown}). "
                             f"Commit or discard them there, then sync again.")
                    steps.append(error)
                else:
                    co_res = subprocess.run(
                        ["git", "checkout", "--quiet", target_tag],
                        cwd=target_dir,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    synced = co_res.returncode == 0
                    steps.append(f"Checked out tag '{target_tag}' (rc={co_res.returncode})")
                    if not synced:
                        error = f"Could not check out '{target_tag}': {_last_line(co_res.stderr)}"
            else:
                # Fallback to git pull --ff-only on current branch if tag is not yet pushed
                pull_res = subprocess.run(
                    ["git", "pull", "--ff-only"],
                    cwd=target_dir,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                synced = pull_res.returncode == 0
                steps.append(f"Tag '{target_tag}' not found locally; ran git pull --ff-only (rc={pull_res.returncode})")
                if not synced:
                    error = f"Tag '{target_tag}' not found and git pull failed: {_last_line(pull_res.stderr)}"
        except Exception as e:
            error = f"Git sync failed: {e}"
            steps.append(error)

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
        "error": error,
        "steps": steps,
        "playbook_run": playbook_run,
    }
