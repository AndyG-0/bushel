#!/usr/bin/env python3
"""
State & Execution Log Manager
Tracks playbook execution status, run history, and log files for CLI and GUI parity.
"""

import os
import sys
import json
import time
import uuid
import subprocess
from datetime import datetime, timezone

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
PLAYBOOKS_DIR = os.path.join(WORKSPACE_DIR, "playbooks")

STATE_BASE_DIR = os.path.expanduser("~/.local/state/mac-os-setup")
STATE_DIR = STATE_BASE_DIR
LOGS_DIR = os.path.join(STATE_BASE_DIR, "logs")
STATUS_FILE = os.path.join(STATE_DIR, "status.json")
HISTORY_FILE = os.path.join(STATE_DIR, "history.json")
MAX_HISTORY_ENTRIES = 50


def ensure_state_dirs():
    """Ensure state and logs directories exist."""
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(LOGS_DIR, exist_ok=True)


def _now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_last_run_status():
    """Return the status dictionary of the most recent playbook run."""
    ensure_state_dirs()
    if os.path.exists(STATUS_FILE):
        try:
            with open(STATUS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "run_id": None,
        "playbook": None,
        "status": "never_run",
        "success": None,
        "exit_code": None,
        "started_at": None,
        "completed_at": None,
        "duration_seconds": 0.0,
        "tags": [],
        "dry_run": False,
        "channel": "stable",
        "log_file": None,
        "summary": "No playbook runs recorded yet.",
    }


def get_run_history(limit=20):
    """Return list of historical playbook runs (most recent first)."""
    ensure_state_dirs()
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                history = json.load(f)
                if isinstance(history, list):
                    return history[:limit]
        except Exception:
            pass
    return []


def record_run_result(record):
    """Persist run result to status.json and prepend to history.json."""
    ensure_state_dirs()
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)

    history = get_run_history(limit=MAX_HISTORY_ENTRIES)
    # Replace existing entry if same run_id (e.g., transitioning from running -> completed)
    history = [h for h in history if h.get("run_id") != record.get("run_id")]
    history.insert(0, record)
    history = history[:MAX_HISTORY_ENTRIES]

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2)


def get_log_content(run_id=None, tail_lines=100):
    """Read log content for a specific run_id or the latest run."""
    ensure_state_dirs()
    target_log = None

    if run_id:
        for item in get_run_history(limit=MAX_HISTORY_ENTRIES):
            if item.get("run_id") == run_id:
                target_log = item.get("log_file")
                break
    else:
        last = get_last_run_status()
        target_log = last.get("log_file")

    # Fallback to daily-cleanup.log if no state log exists yet
    if not target_log or not os.path.exists(target_log):
        daily_log = os.path.expanduser("~/Library/Logs/mac-os-setup/daily-cleanup.log")
        if os.path.exists(daily_log):
            target_log = daily_log

    if not target_log or not os.path.exists(target_log):
        return {
            "run_id": run_id,
            "log_file": target_log,
            "content": "No log file found.",
            "lines": [],
        }

    try:
        with open(target_log, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        selected = all_lines[-tail_lines:] if tail_lines and tail_lines > 0 else all_lines
        return {
            "run_id": run_id,
            "log_file": target_log,
            "content": "".join(selected),
            "lines": [line.rstrip("\n") for line in selected],
            "total_lines": len(all_lines),
        }
    except Exception as e:
        return {
            "run_id": run_id,
            "log_file": target_log,
            "content": f"Error reading log file: {e}",
            "lines": [],
        }


def execute_playbook(
    playbook_name,
    tags=None,
    extra_vars=None,
    dry_run=False,
    stream_output=True,
    channel="stable",
):
    """
    Execute an Ansible playbook, capture logs to ~/.local/state/mac-os-setup/logs/,
    and update ~/.local/state/mac-os-setup/{status,history}.json.
    """
    ensure_state_dirs()
    if not playbook_name.endswith(".yml"):
        playbook_name = f"{playbook_name}.yml"

    playbook_path = (
        playbook_name
        if os.path.isabs(playbook_name)
        else os.path.join(PLAYBOOKS_DIR, playbook_name)
    )
    short_name = os.path.basename(playbook_path).replace(".yml", "")

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    log_file = os.path.join(LOGS_DIR, f"run-{run_id}-{short_name}.log")

    cmd = ["ansible-playbook", playbook_path]
    tag_list = []
    if tags:
        if isinstance(tags, str):
            tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        else:
            tag_list = list(tags)
        if tag_list:
            cmd.extend(["--tags", ",".join(tag_list)])

    merged_vars = dict(extra_vars) if extra_vars else {}
    if dry_run:
        merged_vars["dry_run"] = "true"

    for k, v in merged_vars.items():
        val_str = str(v).lower() if isinstance(v, bool) else str(v)
        cmd.extend(["-e", f"{k}={val_str}"])

    started_at = _now_iso()
    start_ts = time.time()

    running_record = {
        "run_id": run_id,
        "playbook": os.path.basename(playbook_path),
        "command": " ".join(cmd),
        "status": "running",
        "success": None,
        "exit_code": None,
        "started_at": started_at,
        "completed_at": None,
        "duration_seconds": 0.0,
        "tags": tag_list,
        "dry_run": bool(dry_run),
        "channel": channel,
        "log_file": log_file,
        "summary": f"Running {os.path.basename(playbook_path)}...",
    }
    record_run_result(running_record)

    exit_code = 1
    try:
        with open(log_file, "w", encoding="utf-8") as lf:
            header = (
                f"=== macOS Setup Playbook Run [{run_id}] ===\n"
                f"Started : {started_at}\n"
                f"Command : {' '.join(cmd)}\n"
                f"Channel : {channel}\n"
                f"==========================================\n\n"
            )
            lf.write(header)
            lf.flush()

            env = os.environ.copy()
            env["PATH"] = (
                "/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:"
                "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + env.get("PATH", "")
            )

            proc = subprocess.Popen(
                cmd,
                cwd=WORKSPACE_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
            )
            for line in proc.stdout:
                lf.write(line)
                lf.flush()
                if stream_output:
                    sys.stdout.write(line)
                    sys.stdout.flush()
            proc.wait()
            exit_code = proc.returncode
    except Exception as e:
        exit_code = 1
        with open(log_file, "a", encoding="utf-8") as lf:
            lf.write(f"\nERROR executing playbook: {e}\n")
        if stream_output:
            print(f"❌ Error executing playbook: {e}")

    duration = round(time.time() - start_ts, 2)
    completed_at = _now_iso()
    success = exit_code == 0
    status_str = "success" if success else "failed"
    summary = (
        f"Playbook {os.path.basename(playbook_path)} completed successfully in {duration}s."
        if success
        else f"Playbook {os.path.basename(playbook_path)} failed (exit code {exit_code}) after {duration}s."
    )

    final_record = {
        "run_id": run_id,
        "playbook": os.path.basename(playbook_path),
        "command": " ".join(cmd),
        "status": status_str,
        "success": success,
        "exit_code": exit_code,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_seconds": duration,
        "tags": tag_list,
        "dry_run": bool(dry_run),
        "channel": channel,
        "log_file": log_file,
        "summary": summary,
    }
    record_run_result(final_record)
    return final_record
