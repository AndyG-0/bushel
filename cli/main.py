#!/usr/bin/env python3
"""
Unified Utility CLI for macOS Blueprint Setup, Maintenance, Cleanup, Channels & GUI
Provides 100% feature parity with the GUI dashboard.
"""

import os
import sys
import json
import argparse
import subprocess

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from disk_scanner import get_disk_summary, get_category_sizes, format_bytes
from state_manager import (
    get_last_run_status,
    get_run_history,
    get_log_content,
    execute_playbook,
)
from catalog import (
    get_full_catalog_summary,
    set_optional_package_enabled,
)
from channel_manager import (
    VALID_CHANNELS,
    get_channel_status,
    update_channel_settings,
    sync_channel,
)
from brew_manager import (
    get_brew_autoupdate_settings,
    update_brew_autoupdate_settings,
)
from tui import (
    get_current_schedule,
    update_schedule_in_vars,
    parse_time_input,
    format_schedule_time,
    is_launchagent_loaded,
    check_outdated_software,
    PLIST_PATH,
)


def gather_full_status():
    """Gather complete system, playbook, channel, schedule, brew, catalog, and disk status."""
    disk = get_disk_summary()
    last_run = get_last_run_status()
    channel = get_channel_status()
    brew_au = get_brew_autoupdate_settings()
    catalog = get_full_catalog_summary()
    sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
    daemon_loaded = is_launchagent_loaded()

    return {
        "last_run": last_run,
        "channel": channel,
        "brew_autoupdate": brew_au,
        "schedule": {
            "hour": sched_h,
            "minute": sched_m,
            "formatted_time": format_schedule_time(sched_h, sched_m),
            "daemon_loaded": daemon_loaded,
            "include_cleanup": sched_clean,
            "include_updates": sched_upd,
            "auto_pull": channel["auto_pull"],
            "rerun_playbook": channel["rerun_playbook"],
        },
        "catalog_summary": {
            "core_installed": catalog["core_installed_count"],
            "core_total": catalog["core_total_count"],
            "optional_installed": catalog["optional_installed_count"],
            "optional_enabled": catalog["optional_enabled_count"],
            "optional_total": catalog["optional_total_count"],
        },
        "disk": disk,
    }


def cmd_status(args):
    status = gather_full_status()
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
        return 0

    lr = status["last_run"]
    ch = status["channel"]
    br = status["brew_autoupdate"]
    sc = status["schedule"]
    cs = status["catalog_summary"]
    dk = status["disk"]

    run_badge = (
        "✅ SUCCESS"
        if lr["success"] is True
        else ("❌ FAILED" if lr["success"] is False else "⚪ NEVER RUN")
    )

    print("=" * 75)
    print("🍎 macOS Blueprint Setup & Maintenance Suite — Status")
    print("=" * 75)
    print(f"Last Playbook Run  : {run_badge} ({lr.get('playbook') or 'N/A'})")
    if lr.get("completed_at"):
        print(f"  Completed At     : {lr['completed_at']} (Duration: {lr['duration_seconds']}s)")
    print(f"Release Channel    : {ch['active_channel'].upper()} -> tag: {ch['target_tag']} (commit: {ch['git']['commit']})")
    print(f"Brew Auto-Update   : {'ENABLED' if br['enabled'] else 'DISABLED'} (Greedy Casks: {'ON' if br['greedy_casks'] else 'OFF'})")
    print(
        f"Daily Scheduler    : {'🟢 ACTIVE' if sc['daemon_loaded'] else '🔴 INACTIVE'} @ {sc['formatted_time']} "
        f"[Auto-Pull: {'ON' if sc['auto_pull'] else 'OFF'}, Rerun: {'ON' if sc['rerun_playbook'] else 'OFF'}, "
        f"Clean: {'ON' if sc['include_cleanup'] else 'OFF'}, Updates: {'ON' if sc['include_updates'] else 'OFF'}]"
    )
    print(f"Core Blueprint     : {cs['core_installed']} / {cs['core_total']} components installed")
    print(
        f"Optional Catalog   : {cs['optional_installed']} installed, "
        f"{cs['optional_enabled']} enabled (of {cs['optional_total']} available)"
    )
    print(f"Disk Capacity      : {dk['used']} used / {dk['free']} free of {dk['total']} ({dk['percent_used']}%)")
    print("=" * 75)
    return 0


def cmd_run(args):
    """Run the full playbook (site.yml by default) or a specified playbook, optionally syncing channel first."""
    if getattr(args, "pull", False):
        sync_channel(
            rerun_playbook=False,
            dry_run=getattr(args, "dry_run", False),
        )

    playbook = getattr(args, "playbook", "site.yml") or "site.yml"
    if not playbook.endswith(".yml"):
        playbook = f"{playbook}.yml"

    tags = None
    if getattr(args, "tags", None):
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]

    ch = get_channel_status()["active_channel"]
    rec = execute_playbook(
        playbook,
        tags=tags,
        dry_run=getattr(args, "dry_run", False),
        stream_output=not getattr(args, "json", False),
        channel=ch,
    )
    if getattr(args, "json", False):
        print(json.dumps(rec, indent=2))
    return 0 if rec["success"] else 1


def cmd_setup(args):
    tags = []
    if getattr(args, "tags", None):
        tags.extend([t.strip() for t in args.tags.split(",") if t.strip()])
    if getattr(args, "core", False):
        tags.append("core")
    if getattr(args, "shell", False):
        tags.append("shell")
    if getattr(args, "languages", False):
        tags.append("languages")
    if getattr(args, "vscode", False):
        tags.append("vscode")
    if getattr(args, "podman", False):
        tags.append("podman")
    if getattr(args, "optional", False):
        tags.append("optional")

    ch = get_channel_status()["active_channel"]
    rec = execute_playbook(
        "setup.yml",
        tags=tags if tags else None,
        dry_run=getattr(args, "dry_run", False),
        stream_output=not getattr(args, "json", False),
        channel=ch,
    )
    if getattr(args, "json", False):
        print(json.dumps(rec, indent=2))
    return 0 if rec["success"] else 1


def cmd_cleanup(args):
    tags = None
    if getattr(args, "tags", None):
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]

    ch = get_channel_status()["active_channel"]
    rec = execute_playbook(
        "cleanup.yml",
        tags=tags,
        dry_run=getattr(args, "dry_run", False),
        stream_output=not getattr(args, "json", False),
        channel=ch,
    )
    if getattr(args, "report", False):
        report_script = os.path.join(WORKSPACE_DIR, "scripts", "generate_html_report.py")
        subprocess.run([sys.executable, report_script], cwd=WORKSPACE_DIR)
        latest_html = os.path.expanduser("~/.local/share/mac-os-setup/reports/latest.html")
        if os.path.exists(latest_html) and not getattr(args, "no_open", False):
            subprocess.run(["open", latest_html])

    if getattr(args, "json", False):
        print(json.dumps(rec, indent=2))
    return 0 if rec["success"] else 1


def cmd_update(args):
    if getattr(args, "check_outdated", False):
        check_outdated_software()
        return 0

    target = getattr(args, "target", "all") or "all"
    tag_map = {
        "all": None,
        "brew": ["brew", "casks"],
        "mas": ["mas"],
        "apps": ["msupdate", "apps"],
        "msupdate": ["msupdate", "apps"],
        "devtools": ["devtools", "pipx", "npm", "pnpm", "uv", "gh"],
        "cli": ["devtools", "pipx", "npm", "pnpm", "uv", "gh"],
        "system": ["system"],
    }
    tags = tag_map.get(target)
    extra_vars = {"update_system_software": "true"} if target == "system" else None
    ch = get_channel_status()["active_channel"]

    rec = execute_playbook(
        "update.yml",
        tags=tags,
        extra_vars=extra_vars,
        dry_run=getattr(args, "dry_run", False),
        stream_output=not getattr(args, "json", False),
        channel=ch,
    )
    if getattr(args, "json", False):
        print(json.dumps(rec, indent=2))
    return 0 if rec["success"] else 1


def cmd_optional(args):
    action = getattr(args, "action", "list") or "list"
    packages = getattr(args, "packages", []) or []

    if action in ("enable", "disable"):
        if not packages:
            print(f"❌ Please specify at least one package ID to {action}.")
            return 1
        enable_flag = action == "enable"
        for pkg_id in packages:
            try:
                set_optional_package_enabled(pkg_id, enabled=enable_flag)
            except ValueError as e:
                print(f"❌ {e}")
                return 1

    if action == "install":
        ch = get_channel_status()["active_channel"]
        rec = execute_playbook(
            "setup.yml",
            tags=["optional"],
            dry_run=getattr(args, "dry_run", False),
            stream_output=not getattr(args, "json", False),
            channel=ch,
        )
        if getattr(args, "json", False):
            print(json.dumps(rec, indent=2))
        return 0 if rec["success"] else 1

    summary = get_full_catalog_summary()
    if getattr(args, "json", False):
        print(json.dumps(summary, indent=2))
        return 0

    print("=" * 80)
    print("📦 Core Blueprint Components")
    print("=" * 80)
    for item in summary["core"]:
        inst = "✅ Installed" if item["installed"] else "⚪ Not Installed"
        print(f"  {item['id']:<16} | {inst:<16} | {item['name']} ({item['category']})")

    print("\n" + "=" * 80)
    print("🧩 Optional Software Catalog (Toggleable via CLI & GUI)")
    print("=" * 80)
    for item in summary["optional"]:
        en = "[✓ Enabled] " if item["enabled"] else "[  Disabled]"
        inst = "✅ Installed" if item["installed"] else "⚪ Not Installed"
        print(f"  {item['id']:<22} | {en} | {inst:<16} | {item['name']} ({item['category']})")
    print("=" * 80)
    return 0


def cmd_brew_autoupdate(args):
    action = getattr(args, "action", "status") or "status"
    enabled = None
    if action == "enable":
        enabled = True
    elif action == "disable":
        enabled = False

    greedy = None
    if getattr(args, "greedy", False):
        greedy = True
    elif getattr(args, "no_greedy", False):
        greedy = False

    interval = getattr(args, "interval", None)
    if enabled is not None or greedy is not None or interval is not None or getattr(args, "native_tap", False):
        settings = update_brew_autoupdate_settings(
            enabled=enabled,
            interval_seconds=interval,
            greedy_casks=greedy,
            configure_native_tap=getattr(args, "native_tap", False),
        )
    else:
        settings = get_brew_autoupdate_settings()

    if getattr(args, "json", False):
        print(json.dumps(settings, indent=2))
        return 0

    print("=" * 70)
    print("🍺 Homebrew Auto-Update Configuration")
    print("=" * 70)
    print(f"Auto-Update Enabled     : {'✅ YES' if settings['enabled'] else '❌ NO'}")
    print(f"Update Interval         : {settings['interval_seconds']} seconds")
    print(f"Greedy Casks (--greedy) : {'✅ YES' if settings['greedy_casks'] else '❌ NO'}")
    print(f"Prune Old Caches        : {'✅ YES' if settings['cleanup_prune_all'] else '❌ NO'}")
    print(f"Homebrew Installed      : {'✅ YES' if settings['brew_installed'] else '❌ NO'}")
    print("Management Mode         : Brew manages package versions; Ansible only ensures installation.")
    print("=" * 70)
    return 0


def cmd_channel(args):
    action = getattr(args, "action", "status") or "status"
    target = getattr(args, "channel_name", None)

    if action == "set":
        if not target or target not in VALID_CHANNELS:
            print(f"❌ Please specify a valid channel: {', '.join(VALID_CHANNELS)}")
            return 1
        update_channel_settings(channel=target)
        status = get_channel_status()
        if getattr(args, "json", False):
            print(json.dumps(status, indent=2))
        else:
            print(f"✅ Switched release channel to '{target}' (target tag: {status['target_tag']}).")
        return 0

    if action == "sync":
        res = sync_channel(
            channel=target if target in VALID_CHANNELS else None,
            rerun_playbook=getattr(args, "rerun", False),
            dry_run=getattr(args, "dry_run", False),
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2))
        else:
            print(f"🔄 Channel Sync [{res['channel']}] -> Tag: {res['target_tag']}")
            for step in res["steps"]:
                print(f"  • {step}")
        return 0

    status = get_channel_status()
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
        return 0

    print("=" * 75)
    print("📡 Release Channels (GitHub Pages Manifest)")
    print("=" * 75)
    print(f"Active Channel     : {status['active_channel']} (Target Tag: {status['target_tag']})")
    print(f"Manifest URL       : {status['manifest_url']} (Source: {status['manifest_source']})")
    print(f"Scheduled Auto-Pull: {'ENABLED' if status['auto_pull'] else 'DISABLED'}")
    print(f"Scheduled Rerun    : {'ENABLED' if status['rerun_playbook'] else 'DISABLED'}")
    print(f"Local Git State    : branch={status['git']['branch']}, commit={status['git']['commit']}, tag={status['git']['tag']}")
    print("\nAvailable Channels:")
    for ch_name, ch_info in status["available_channels"].items():
        marker = "👉" if ch_name == status["active_channel"] else "  "
        print(f"  {marker} {ch_name:<8} -> tag: {ch_info.get('tag', 'N/A'):<14} | {ch_info.get('description', '')}")
    print("=" * 75)
    return 0


def cmd_schedule(args):
    changed = False
    if getattr(args, "time", None):
        parsed = parse_time_input(args.time)
        if not parsed:
            print(f"❌ Invalid time format: {args.time}")
            return 1
        update_schedule_in_vars(hour=parsed[0], minute=parsed[1])
        changed = True

    if getattr(args, "auto_pull", None) in ("on", "off"):
        update_channel_settings(auto_pull=(args.auto_pull == "on"))
        changed = True

    if getattr(args, "rerun", None) in ("on", "off"):
        update_channel_settings(rerun_playbook=(args.rerun == "on"))
        changed = True

    if getattr(args, "cleanup", None) in ("on", "off"):
        update_schedule_in_vars(cleanup_enabled=(args.cleanup == "on"))
        changed = True

    if getattr(args, "updates", None) in ("on", "off"):
        update_schedule_in_vars(updates_enabled=(args.updates == "on"))
        changed = True

    if getattr(args, "unload", False):
        if os.path.exists(PLIST_PATH):
            subprocess.run(["launchctl", "unload", PLIST_PATH])
        if not getattr(args, "json", False):
            print("🛑 LaunchAgent unloaded.")

    if changed or getattr(args, "reload", False):
        cur_h, cur_m, _, _ = get_current_schedule()
        ch = get_channel_status()["active_channel"]
        execute_playbook(
            "schedule.yml",
            extra_vars={"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m},
            stream_output=not getattr(args, "json", False),
            channel=ch,
        )

    status = gather_full_status()["schedule"]
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
        return 0

    print("=" * 75)
    print("⏰ Daily Automation & GitHub Auto-Pull Schedule")
    print("=" * 75)
    print(f"Daily Run Time          : {status['formatted_time']}")
    print(f"LaunchAgent Status      : {'🟢 Active' if status['daemon_loaded'] else '🔴 Inactive'}")
    print(f"GitHub Auto-Pull        : {'✅ ENABLED' if status['auto_pull'] else '❌ DISABLED'}")
    print(f"Auto-Rerun Setup        : {'✅ ENABLED' if status['rerun_playbook'] else '❌ DISABLED'}")
    print(f"Daily Disk Cleanup      : {'✅ ENABLED' if status['include_cleanup'] else '❌ DISABLED'}")
    print(f"Daily Software Updates  : {'✅ ENABLED' if status['include_updates'] else '❌ DISABLED'}")
    print("=" * 75)
    return 0


def cmd_logs(args):
    if getattr(args, "history", False):
        hist = get_run_history(limit=getattr(args, "limit", 20))
        if getattr(args, "json", False):
            print(json.dumps(hist, indent=2))
            return 0
        print("=" * 85)
        print("📜 Playbook Execution History")
        print("=" * 85)
        if not hist:
            print("  No playbook runs recorded yet.")
        for h in hist:
            badge = "✅ PASS" if h.get("success") else ("🔄 RUN " if h.get("status") == "running" else "❌ FAIL")
            print(
                f"  {h.get('run_id', 'N/A'):<22} | {badge} | {h.get('playbook', 'N/A'):<14} | "
                f"{h.get('duration_seconds', 0):>6}s | ch:{h.get('channel', 'stable'):<6} | {h.get('started_at', '')}"
            )
        print("=" * 85)
        return 0

    log_data = get_log_content(
        run_id=getattr(args, "run_id", None),
        tail_lines=getattr(args, "tail", 100),
    )
    if getattr(args, "json", False):
        print(json.dumps(log_data, indent=2))
        return 0

    print("=" * 80)
    print(f"📄 Log Output ({log_data.get('log_file') or 'N/A'})")
    print("=" * 80)
    print(log_data.get("content", ""))
    return 0


def cmd_gui(args):
    from gui.server import start_gui_server

    start_gui_server(
        host=getattr(args, "host", "127.0.0.1"),
        port=getattr(args, "port", 8765),
        open_browser=not getattr(args, "no_browser", False),
    )
    return 0


def cmd_tui(args):
    from tui import main as tui_main

    tui_main()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bushel",
        description="🍎 Bushel — Unified CLI for macOS Blueprint Provisioning, Cleanup, Channels & GUI",
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON")

    subparsers = parser.add_subparsers(dest="subcommand")

    # status
    p_status = subparsers.add_parser("status", help="Show system, last run, channel, brew, and disk status")
    p_status.add_argument("--json", action="store_true", help="Output JSON")
    p_status.set_defaults(func=cmd_status)

    # run (and apply alias) - Regular manual playbook execution
    for cmd_name in ("run", "apply"):
        p_run = subparsers.add_parser(
            cmd_name,
            help="Manually run the full playbook (site.yml) or a target playbook",
        )
        p_run.add_argument(
            "--playbook",
            "-p",
            type=str,
            default="site.yml",
            help="Playbook to run: site (default), setup, cleanup, update, schedule",
        )
        p_run.add_argument("--pull", action="store_true", help="Sync active release channel from GitHub before running")
        p_run.add_argument("--tags", type=str, help="Comma-separated Ansible tags to run")
        p_run.add_argument("--dry-run", action="store_true", help="Preview playbook run without making changes")
        p_run.add_argument("--json", action="store_true", help="Output JSON")
        p_run.set_defaults(func=cmd_run)

    # setup
    p_setup = subparsers.add_parser("setup", help="Run brand-new MacBook blueprint setup playbook")
    p_setup.add_argument("--core", action="store_true", help="Run core blueprint roles")
    p_setup.add_argument("--shell", action="store_true", help="Run Oh My Zsh, Powerlevel10k & Nerd Fonts role")
    p_setup.add_argument("--languages", action="store_true", help="Run programming languages role")
    p_setup.add_argument("--vscode", action="store_true", help="Run VS Code & extensions role")
    p_setup.add_argument("--podman", action="store_true", help="Run Podman container engine role")
    p_setup.add_argument("--optional", action="store_true", help="Install enabled optional catalog apps")
    p_setup.add_argument("--tags", type=str, help="Comma-separated Ansible tags")
    p_setup.add_argument("--dry-run", action="store_true", help="Preview without making changes")
    p_setup.add_argument("--json", action="store_true", help="Output JSON")
    p_setup.set_defaults(func=cmd_setup)

    # cleanup
    p_cleanup = subparsers.add_parser("cleanup", help="Execute safe disk cleanup and report")
    p_cleanup.add_argument("--dry-run", action="store_true", help="Preview cleanup without deleting")
    p_cleanup.add_argument("--tags", type=str, help="Comma-separated cleanup tags")
    p_cleanup.add_argument("--report", action="store_true", help="Generate and open HTML storage report")
    p_cleanup.add_argument("--no-open", action="store_true", help="Do not open browser when generating report")
    p_cleanup.add_argument("--json", action="store_true", help="Output JSON")
    p_cleanup.set_defaults(func=cmd_cleanup)

    # update
    p_update = subparsers.add_parser("update", help="Run software updates")
    p_update.add_argument("target", nargs="?", default="all", help="Update target: all, brew, mas, apps, devtools, system")
    p_update.add_argument("--check-outdated", action="store_true", help="Scan outdated software")
    p_update.add_argument("--dry-run", action="store_true", help="Dry-run mode")
    p_update.add_argument("--json", action="store_true", help="Output JSON")
    p_update.set_defaults(func=cmd_update)

    # optional
    p_opt = subparsers.add_parser("optional", help="Manage optional software installs")
    p_opt.add_argument("action", nargs="?", default="list", choices=["list", "enable", "disable", "install"])
    p_opt.add_argument("packages", nargs="*", help="Optional package IDs to enable or disable")
    p_opt.add_argument("--dry-run", action="store_true", help="Dry-run install")
    p_opt.add_argument("--json", action="store_true", help="Output JSON")
    p_opt.set_defaults(func=cmd_optional)

    # brew-autoupdate
    p_brew = subparsers.add_parser("brew-autoupdate", help="Control Homebrew automatic updates")
    p_brew.add_argument("action", nargs="?", default="status", choices=["status", "enable", "disable"])
    p_brew.add_argument("--interval", type=int, help="Auto-update interval in seconds (default 86400)")
    p_brew.add_argument("--greedy", action="store_true", help="Enable greedy cask upgrades")
    p_brew.add_argument("--no-greedy", action="store_true", help="Disable greedy cask upgrades")
    p_brew.add_argument("--native-tap", action="store_true", help="Also sync homebrew/autoupdate tap daemon")
    p_brew.add_argument("--json", action="store_true", help="Output JSON")
    p_brew.set_defaults(func=cmd_brew_autoupdate)

    # channel
    p_chan = subparsers.add_parser("channel", help="Manage release channels (stable, test, edge) & GitHub sync")
    p_chan.add_argument("action", nargs="?", default="status", choices=["status", "list", "set", "sync"])
    p_chan.add_argument("channel_name", nargs="?", help="Channel name (stable, test, edge)")
    p_chan.add_argument("--rerun", action="store_true", help="Rerun setup playbook after syncing channel")
    p_chan.add_argument("--dry-run", action="store_true", help="Dry-run channel sync")
    p_chan.add_argument("--json", action="store_true", help="Output JSON")
    p_chan.set_defaults(func=cmd_channel)

    # schedule
    p_sched = subparsers.add_parser("schedule", help="Configure daily automation & scheduled GitHub auto-pull/rerun")
    p_sched.add_argument("--time", type=str, help="Daily run time (e.g. 09:00, 14:30, 8pm)")
    p_sched.add_argument("--auto-pull", choices=["on", "off"], help="Toggle scheduled GitHub channel pull")
    p_sched.add_argument("--rerun", choices=["on", "off"], help="Toggle automatic playbook rerun after pull")
    p_sched.add_argument("--cleanup", choices=["on", "off"], help="Toggle daily disk cleanup")
    p_sched.add_argument("--updates", choices=["on", "off"], help="Toggle daily software updates")
    p_sched.add_argument("--reload", action="store_true", help="Reload LaunchAgent plist")
    p_sched.add_argument("--unload", action="store_true", help="Unload LaunchAgent plist")
    p_sched.add_argument("--json", action="store_true", help="Output JSON")
    p_sched.set_defaults(func=cmd_schedule)

    # logs
    p_logs = subparsers.add_parser("logs", help="View playbook execution logs & run history")
    p_logs.add_argument("--history", action="store_true", help="Show run history table")
    p_logs.add_argument("--last", action="store_true", help="Show logs from the most recent run")
    p_logs.add_argument("--run-id", type=str, help="Show logs for a specific run ID")
    p_logs.add_argument("--tail", type=int, default=100, help="Number of trailing lines to show")
    p_logs.add_argument("--limit", type=int, default=20, help="Number of history records")
    p_logs.add_argument("--json", action="store_true", help="Output JSON")
    p_logs.set_defaults(func=cmd_logs)

    # gui
    p_gui = subparsers.add_parser("gui", help="Launch the local Web/Desktop GUI application")
    p_gui.add_argument("--host", type=str, default="127.0.0.1", help="Host address (default 127.0.0.1)")
    p_gui.add_argument("--port", type=int, default=8765, help="Port number (default 8765)")
    p_gui.add_argument("--no-browser", action="store_true", help="Start server without opening browser/window")
    p_gui.set_defaults(func=cmd_gui)

    # tui
    p_tui = subparsers.add_parser("tui", help="Launch the interactive Curses Terminal User Interface")
    p_tui.set_defaults(func=cmd_tui)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        return cmd_status(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
