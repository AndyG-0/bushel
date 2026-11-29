#!/usr/bin/env python3
"""
Bushel command-line interface: script-safe access to everything the TUI and GUI can do.

Output modes (accepted before or after the subcommand):
  (default)  human-readable output when stdout is a terminal
  --plain    stable, tab-separated, emoji-free output (default when stdout is not a terminal)
  --json     structured JSON
  -q         suppress playbook output and informational messages (exit code only)

Exit codes:
  0 success, 1 playbook/operation failure, 2 usage or validation error, 3 environment error.
"""

import os
import sys
import json
import time
import shutil
import argparse

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from disk_scanner import get_disk_summary, get_category_sizes  # noqa: E402
from state_manager import (  # noqa: E402
    get_run_history,
    get_log_content,
    get_log_chunk,
    get_active_runs,
    execute_playbook,
)
from catalog import (  # noqa: E402
    get_full_catalog_summary,
    get_enabled_optional_ids,
    set_optional_package_enabled,
)
from channel_manager import (  # noqa: E402
    VALID_CHANNELS,
    get_channel_status,
    update_channel_settings,
    sync_channel,
)
from brew_manager import (  # noqa: E402
    get_brew_autoupdate_settings,
    update_brew_autoupdate_settings,
)
from schedule_manager import (  # noqa: E402
    get_current_schedule,
    update_schedule_in_vars,
    parse_time_input,
    unload_schedule,
    get_daemon_log,
)
import actions  # noqa: E402
import backup_cli  # noqa: E402
from actions import gather_full_status  # noqa: E402,F401  (re-exported for backwards compatibility)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_ENV = 3


class CLIError(Exception):
    """Raised for user-facing errors; carries the exit code."""

    def __init__(self, message, code=EXIT_USAGE):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------
def output_mode(args):
    if getattr(args, "json", False):
        return "json"
    if getattr(args, "plain", False):
        return "plain"
    env_mode = os.environ.get("BUSHEL_OUTPUT", "").strip().lower()
    if env_mode in ("human", "plain", "json"):
        return env_mode
    try:
        return "human" if sys.stdout.isatty() else "plain"
    except Exception:
        return "plain"


def is_quiet(args):
    return bool(getattr(args, "quiet", False))


def _plain_value(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (list, tuple)):
        return ",".join(_plain_value(x) for x in v)
    return str(v).replace("\t", " ").replace("\n", " ")


def flatten(data, prefix=""):
    """Flatten nested dicts into (dotted.key, value) pairs for --plain output."""
    rows = []
    if isinstance(data, dict):
        for k, v in data.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                rows.extend(flatten(v, key))
            else:
                rows.append((key, v))
    else:
        rows.append((prefix or "value", data))
    return rows


def print_kv(data, keys=None):
    """Print key<TAB>value lines."""
    for k, v in flatten(data):
        if keys is None or k in keys:
            print(f"{k}\t{_plain_value(v)}")


def _strip_decor(text):
    """Drop leading emoji/symbols from display names for --plain output."""
    s = str(text)
    i = 0
    while i < len(s) and not (s[i].isascii() and s[i].isalnum()):
        i += 1
    return s[i:] if i < len(s) else s


def print_rows(records, columns):
    """Print one tab-separated record per line (no header, stable column order)."""
    for rec in records:
        print("\t".join(_plain_value(_strip_decor(rec.get(c)) if c == "name" else rec.get(c)) for c in columns))


def emit(args, data, human=None, plain=None):
    """Render ``data`` in the selected output mode."""
    mode = output_mode(args)
    if mode == "json":
        print(json.dumps(data, indent=2, default=str))
    elif mode == "plain":
        if plain:
            plain(data)
        else:
            print_kv(data)
    else:
        if is_quiet(args):
            return
        if human:
            human(data)
        else:
            print_kv(data)


def info(args, msg):
    """Informational message: human mode only, never pollutes plain/json stdout."""
    if output_mode(args) == "human" and not is_quiet(args):
        print(msg)


def err(msg):
    print(f"bushel: error: {msg}", file=sys.stderr)


def _split_multi(values):
    """Accept repeated and/or comma-separated values: ['a,b', 'c'] -> ['a','b','c']."""
    out = []
    for v in values or []:
        out.extend(x.strip() for x in str(v).split(",") if x.strip())
    return out


# --------------------------------------------------------------------------
# Playbook execution
# --------------------------------------------------------------------------
def _require_ansible():
    if not shutil.which("ansible-playbook"):
        raise CLIError("ansible-playbook not found on PATH (run scripts/bootstrap.sh).", EXIT_ENV)


def run_and_report(args, playbook, tags=None, extra_vars=None):
    """Run a playbook honoring output flags and return the exit code."""
    mode = output_mode(args)
    stream = mode != "json" and not is_quiet(args)
    rec = execute_playbook(
        playbook,
        tags=tags,
        extra_vars=extra_vars,
        dry_run=getattr(args, "dry_run", False),
        stream_output=stream,
        channel=get_channel_status()["active_channel"],
    )
    if mode == "json":
        print(json.dumps(rec, indent=2, default=str))
    elif mode == "plain":
        print_kv(rec, keys={"run_id", "playbook", "status", "success", "exit_code", "duration_seconds", "log_file"})
    elif not is_quiet(args):
        badge = "✅" if rec.get("success") else "❌"
        print(f"\n{badge} {rec.get('summary') or rec.get('status')} (run {rec.get('run_id')})")
    return EXIT_OK if rec.get("success") else EXIT_FAILURE


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------
def _human_status(status):
    lr = status["last_run"]
    ch = status["channel"]
    br = status["brew_autoupdate"]
    sc = status["schedule"]
    cs = status["catalog_summary"]
    dk = status["disk"]
    run_badge = (
        "✅ SUCCESS"
        if lr["success"] is True
        else ("❌ FAILED" if lr["success"] is False else ("🔄 RUNNING" if lr.get("status") == "running" else "⚪ NEVER RUN"))
    )
    print("=" * 75)
    print("🍎 Bushel — macOS Blueprint Setup & Maintenance Suite — Status")
    print("=" * 75)
    env_label = "GLOBAL INSTALL" if status.get("environment") == "global" else "LOCAL DEV / ISOLATED TEST"
    print(f"Execution Mode     : {env_label} ({status.get('workspace_dir')})")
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
    bk = status.get("backup") or {}
    if bk.get("error"):
        print(f"Backup             : ❌ config error: {bk['error']}")
    elif not bk.get("configured"):
        print("Backup             : ⚪ not configured (run: bushel backup setup)")
    else:
        dl = ", ".join(f"{d['name']}={d['status']}" for d in bk["destinations"])
        print(f"Backup             : {'🟢' if bk['schedule_loaded'] else '🔴'} {bk['schedule']} [{dl}]"
              f"{' • due' if bk['any_due'] else ''}{'' if bk['passphrase_set'] else ' • ⚠️ no secrets passphrase'}")
        if bk.get("state_source") == "installed Bushel":
            print("                     ℹ️  history of the installed Bushel (this is a development checkout)")
        if bk.get("setup_complete") is False:
            print(f"                     🧭 setup incomplete, next: {bk.get('next_step')} (bushel backup setup)")
    print("=" * 75)


def _plain_status(status):
    # Drop the bulky channel manifest from key/value output; it is available via `channel --json`.
    trimmed = dict(status)
    trimmed["channel"] = {k: v for k, v in status["channel"].items() if k != "available_channels"}
    print_kv(trimmed)


def cmd_status(args):
    emit(args, gather_full_status(), human=_human_status, plain=_plain_status)
    return EXIT_OK


# --------------------------------------------------------------------------
# run / setup / blueprint
# --------------------------------------------------------------------------
def cmd_run(args):
    """Run the full playbook (site.yml by default) or a specified playbook, optionally syncing channel first."""
    try:
        playbook = actions.normalize_playbook(getattr(args, "playbook", "site.yml"))
    except ValueError as e:
        raise CLIError(str(e))
    _require_ansible()

    if getattr(args, "pull", False):
        res = sync_channel(rerun_playbook=False, dry_run=getattr(args, "dry_run", False))
        for step in res.get("steps", []):
            info(args, f"  • {step}")
        if res.get("error"):
            print(f"⚠️  Not updated: {res['error']}", file=sys.stderr)

    return run_and_report(args, playbook, tags=actions.parse_tags(getattr(args, "tags", None)))


def cmd_setup(args):
    tags = actions.parse_tags(getattr(args, "tags", None)) or []
    for flag in ("core", "shell", "languages", "vscode", "podman", "optional"):
        if getattr(args, flag, False):
            tags.append(flag)
    items = _split_multi(getattr(args, "item", None))
    if items:
        try:
            tags.extend(actions.resolve_blueprint_tags(items))
        except ValueError as e:
            raise CLIError(str(e))
    tags = list(dict.fromkeys(tags))
    _require_ansible()
    return run_and_report(args, "setup.yml", tags=tags or None)


def cmd_blueprint(args):
    cat = get_full_catalog_summary()
    data = {
        "core": cat["core"],
        "core_installed_count": cat["core_installed_count"],
        "core_total_count": cat["core_total_count"],
        "vscode_extensions": cat.get("vscode_extensions", []),
    }

    def human(d):
        print("=" * 80)
        print(f"📦 Core Blueprint Components ({d['core_installed_count']}/{d['core_total_count']} installed)")
        print("=" * 80)
        for it in d["core"]:
            inst = "✅ Installed" if it["installed"] else "⚪ Not Installed"
            print(f"  {it['id']:<16} | {inst:<16} | {it['name']} ({it['category']}) [tags: {','.join(it.get('tags', []))}]")
        if d["vscode_extensions"]:
            print("\n🧩 VS Code Extensions")
            for ext in d["vscode_extensions"]:
                print(f"  {'✓' if ext.get('installed') else '○'} {ext.get('id')}")
        print("=" * 80)

    def plain(d):
        print_rows([dict(it, kind="core") for it in d["core"]], ["kind", "id", "installed", "category", "tags", "name"])
        print_rows([dict(e, kind="vscode") for e in d["vscode_extensions"]], ["kind", "id", "installed"])

    emit(args, data, human=human, plain=plain)
    return EXIT_OK


# --------------------------------------------------------------------------
# storage / cleanup / report
# --------------------------------------------------------------------------
def cmd_storage(args):
    cats = get_category_sizes()
    data = {
        "disk": get_disk_summary(),
        "categories": [{k: v for k, v in c.items() if k != "paths"} for c in cats],
    }

    def human(d):
        dk = d["disk"]
        print("=" * 75)
        print(f"💾 Disk: {dk['used']} used / {dk['free']} free of {dk['total']} ({dk['percent_used']}%)")
        print("=" * 75)
        for c in d["categories"]:
            print(f"  {c['tag']:<12} {c['size_human']:>12}  {c['name']}")
        print("=" * 75)
        print("Clean with: bushel cleanup --category TAG[,TAG...] [--dry-run]")

    def plain(d):
        print_rows(d["categories"], ["tag", "size_bytes", "size_human", "name"])

    emit(args, data, human=human, plain=plain)
    return EXIT_OK


def cmd_cleanup(args):
    tags = actions.parse_tags(getattr(args, "tags", None)) or []
    tags.extend(_split_multi(getattr(args, "category", None)))
    tags = list(dict.fromkeys(tags))
    if tags:
        try:
            actions.validate_cleanup_tags(tags)
        except ValueError as e:
            raise CLIError(str(e))
        if "report" not in tags:
            tags.append("report")
    _require_ansible()
    rc = run_and_report(args, "cleanup.yml", tags=tags or None)

    if getattr(args, "report", False):
        res = actions.generate_report(open_browser=not getattr(args, "no_open", False))
        if not res["ok"]:
            err(f"report generation failed (exit {res['exit_code']})")
            rc = rc or EXIT_FAILURE
        else:
            info(args, f"📊 Report: {res['path']}")
    return rc


def cmd_report(args):
    res = actions.generate_report(open_browser=getattr(args, "open", False))
    data = {"ok": res["ok"], "path": res["path"], "exit_code": res["exit_code"]}
    emit(
        args,
        data,
        human=lambda d: print(f"{'📊 Report written to' if d['ok'] else '❌ Report failed:'} {d['path']}"),
        plain=lambda d: print(d["path"]) if d["ok"] else None,
    )
    if not res["ok"]:
        err(res["output"].strip().splitlines()[-1] if res["output"].strip() else "report generation failed")
        return EXIT_FAILURE
    return EXIT_OK


# --------------------------------------------------------------------------
# update / outdated
# --------------------------------------------------------------------------
def _emit_targets(args):
    targets = actions.get_upgrade_targets()

    def human(ts):
        print("Upgrade targets (bushel update TARGET [TARGET ...]):")
        for t in ts:
            default = "default" if t["selected"] else "opt-in"
            print(f"  {t['id']:<10} [{default:<7}] {t['name']} — {t['desc']}")
        print("Aliases: " + ", ".join(f"{k}→{'+'.join(v)}" for k, v in actions.UPGRADE_ALIASES.items()) + ", all")

    emit(args, targets, human=human, plain=lambda ts: print_rows(ts, ["id", "selected", "tags", "name"]))
    return EXIT_OK


def cmd_outdated(args):
    results = actions.scan_outdated()
    emit(
        args,
        results,
        human=lambda r: print(actions.format_outdated_report(r)),
        plain=lambda r: [print(f"{e['id']}\t{it}") for e in r if e["kind"] == "outdated" for it in e["items"]],
    )
    return EXIT_OK


def cmd_update(args):
    if getattr(args, "list_targets", False):
        return _emit_targets(args)
    if getattr(args, "check_outdated", False):
        return cmd_outdated(args)
    try:
        ids = actions.expand_upgrade_targets(getattr(args, "targets", None) or ["all"])
        tags, extra_vars = actions.resolve_upgrade(ids)
    except ValueError as e:
        raise CLIError(str(e))
    _require_ansible()
    return run_and_report(args, "update.yml", tags=tags, extra_vars=extra_vars)


# --------------------------------------------------------------------------
# optional catalog
# --------------------------------------------------------------------------
def cmd_optional(args):
    action = getattr(args, "action", "list") or "list"
    packages = _split_multi(getattr(args, "packages", None))
    filt = getattr(args, "filter", None)

    if action in ("enable", "disable"):
        enable_flag = action == "enable"
        if getattr(args, "all", False):
            cat = get_full_catalog_summary()
            packages = [it["id"] for it in actions.filter_optional_items(cat["optional"], filt)]
            if not packages:
                raise CLIError(f"No optional packages match filter '{filt}'.")
        if not packages:
            raise CLIError(f"Specify at least one package ID to {action} (or --all [--filter Q]).")
        try:
            if len(packages) == 1:
                set_optional_package_enabled(packages[0], enabled=enable_flag)
            else:
                actions.set_optional_bulk(packages, enable_flag, set(get_enabled_optional_ids()))
        except ValueError as e:
            raise CLIError(str(e))
        info(args, f"{'✅ Enabled' if enable_flag else '⚪ Disabled'}: {', '.join(packages)}")
        if output_mode(args) != "human":
            emit(args, {"action": action, "packages": packages, "enabled": sorted(get_enabled_optional_ids())})
        return EXIT_OK

    if action == "install":
        _require_ansible()
        return run_and_report(args, "setup.yml", tags=["optional"])

    summary = get_full_catalog_summary()
    if filt:
        summary = dict(summary, optional=actions.filter_optional_items(summary["optional"], filt))

    def human(s):
        print("=" * 80)
        print("📦 Core Blueprint Components")
        print("=" * 80)
        for item in s["core"]:
            inst = "✅ Installed" if item["installed"] else "⚪ Not Installed"
            print(f"  {item['id']:<16} | {inst:<16} | {item['name']} ({item['category']})")
        print("\n" + "=" * 80)
        print("🧩 Optional Software Catalog (Toggleable via CLI, TUI & GUI)")
        print("=" * 80)
        for item in s["optional"]:
            en = "[✓ Enabled] " if item["enabled"] else "[  Disabled]"
            inst = "✅ Installed" if item["installed"] else "⚪ Not Installed"
            print(f"  {item['id']:<22} | {en} | {inst:<16} | {item['name']} ({item['category']})")
        print("=" * 80)

    emit(
        args,
        summary,
        human=human,
        plain=lambda s: print_rows(s["optional"], ["id", "enabled", "installed", "category", "name"]),
    )
    return EXIT_OK


# --------------------------------------------------------------------------
# brew auto-update
# --------------------------------------------------------------------------
def cmd_brew_autoupdate(args):
    action = getattr(args, "action", "status") or "status"
    enabled = {"enable": True, "disable": False}.get(action)

    greedy = True if getattr(args, "greedy", False) else (False if getattr(args, "no_greedy", False) else None)
    prune = True if getattr(args, "prune", False) else (False if getattr(args, "no_prune", False) else None)
    interval = getattr(args, "interval", None)
    native_tap = getattr(args, "native_tap", False)

    if any(v is not None for v in (enabled, greedy, prune, interval)) or native_tap:
        settings = update_brew_autoupdate_settings(
            enabled=enabled,
            interval_seconds=interval,
            greedy_casks=greedy,
            cleanup_prune_all=prune,
            configure_native_tap=native_tap,
        )
    else:
        settings = get_brew_autoupdate_settings()

    def human(s):
        print("=" * 70)
        print("🍺 Homebrew Auto-Update Configuration")
        print("=" * 70)
        print(f"Auto-Update Enabled     : {'✅ YES' if s['enabled'] else '❌ NO'}")
        print(f"Update Interval         : {s['interval_seconds']} seconds")
        print(f"Greedy Casks (--greedy) : {'✅ YES' if s['greedy_casks'] else '❌ NO'}")
        print(f"Prune Old Caches        : {'✅ YES' if s['cleanup_prune_all'] else '❌ NO'}")
        print(f"Homebrew Installed      : {'✅ YES' if s['brew_installed'] else '❌ NO'}")
        print("Management Mode         : Brew manages package versions; Ansible only ensures installation.")
        print("=" * 70)

    emit(args, settings, human=human)
    return EXIT_OK


# --------------------------------------------------------------------------
# channel
# --------------------------------------------------------------------------
def cmd_channel(args):
    action = getattr(args, "action", "status") or "status"
    target = getattr(args, "channel_name", None)

    if target and target not in VALID_CHANNELS:
        raise CLIError(f"Invalid channel '{target}'. Choose from: {', '.join(VALID_CHANNELS)}")

    if action == "set":
        if not target:
            raise CLIError(f"Specify a channel: {', '.join(VALID_CHANNELS)}")
        update_channel_settings(channel=target)
        status = get_channel_status()
        emit(
            args,
            {"active_channel": status["active_channel"], "target_tag": status["target_tag"]},
            human=lambda d: print(f"✅ Switched release channel to '{d['active_channel']}' (target tag: {d['target_tag']})."),
        )
        return EXIT_OK

    if action == "sync":
        res = sync_channel(
            channel=target,
            rerun_playbook=getattr(args, "rerun", False),
            dry_run=getattr(args, "dry_run", False),
        )

        def human(r):
            print(f"🔄 Channel Sync [{r['channel']}] -> Tag: {r['target_tag']}")
            for step in r["steps"]:
                print(f"  • {step}")
            if not r["synced"]:
                print(f"❌ Not updated: {r.get('error') or 'see the steps above'}")

        def plain(r):
            print_kv({k: v for k, v in r.items() if k != "steps"})
            for step in r.get("steps", []):
                print(f"step\t{_plain_value(step)}")

        emit(args, res, human=human, plain=plain)
        playbook_ok = not res.get("playbook_run") or res["playbook_run"].get("success", True)
        return EXIT_OK if res["synced"] and playbook_ok else EXIT_FAILURE

    status = get_channel_status()

    def human(s):
        print("=" * 75)
        print("📡 Release Channels (GitHub Pages Manifest)")
        print("=" * 75)
        print(f"Active Channel     : {s['active_channel']} (Target Tag: {s['target_tag']})")
        print(f"Manifest URL       : {s['manifest_url']} (Source: {s['manifest_source']})")
        print(f"Scheduled Auto-Pull: {'ENABLED' if s['auto_pull'] else 'DISABLED'}")
        print(f"Scheduled Rerun    : {'ENABLED' if s['rerun_playbook'] else 'DISABLED'}")
        print(f"Local Git State    : branch={s['git']['branch']}, commit={s['git']['commit']}, tag={s['git']['tag']}")
        print("\nAvailable Channels:")
        for ch_name, ch_info in s["available_channels"].items():
            marker = "👉" if ch_name == s["active_channel"] else "  "
            print(f"  {marker} {ch_name:<8} -> tag: {ch_info.get('tag', 'N/A'):<14} | {ch_info.get('description', '')}")
        print("=" * 75)

    def plain(s):
        if action == "list":
            for name, ch_info in s["available_channels"].items():
                print(f"{name}\t{ch_info.get('tag', '')}\t{_plain_value(name == s['active_channel'])}")
        else:
            print_kv({k: v for k, v in s.items() if k != "available_channels"})

    emit(args, status, human=human, plain=plain)
    return EXIT_OK


# --------------------------------------------------------------------------
# schedule
# --------------------------------------------------------------------------
def cmd_schedule(args):
    if getattr(args, "show_log", False):
        log = get_daemon_log(lines=getattr(args, "lines", 25))

        def human(d):
            if not d["exists"]:
                print(f"ℹ️ No daemon logs found yet at {d['log_file']}.")
                return
            print(f"📜 {d['log_file']}")
            print("-" * 75)
            print(d["content"], end="" if d["content"].endswith("\n") else "\n")

        emit(args, log, human=human, plain=lambda d: print(d["content"], end=""))
        return EXIT_OK

    changed = False
    if getattr(args, "time", None):
        parsed = parse_time_input(args.time)
        if not parsed:
            raise CLIError(f"Invalid time format '{args.time}' (use HH:MM, 2:30pm, 9am).")
        update_schedule_in_vars(hour=parsed[0], minute=parsed[1])
        changed = True

    for flag, setter in (
        ("auto_pull", lambda v: update_channel_settings(auto_pull=v)),
        ("rerun", lambda v: update_channel_settings(rerun_playbook=v)),
        ("cleanup", lambda v: update_schedule_in_vars(cleanup_enabled=v)),
        ("updates", lambda v: update_schedule_in_vars(updates_enabled=v)),
    ):
        val = getattr(args, flag, None)
        if val in ("on", "off"):
            setter(val == "on")
            changed = True

    rc = EXIT_OK
    if getattr(args, "unload", False):
        if unload_schedule():
            info(args, "🛑 LaunchAgent unloaded.")
        else:
            info(args, "⚠️ No LaunchAgent plist found to unload.")
    elif changed or getattr(args, "reload", False):
        _require_ansible()
        cur_h, cur_m, _, _ = get_current_schedule()
        rec = execute_playbook(
            "schedule.yml",
            extra_vars={"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m},
            stream_output=output_mode(args) != "json" and not is_quiet(args),
            channel=get_channel_status()["active_channel"],
        )
        rc = EXIT_OK if rec.get("success") else EXIT_FAILURE

    status = gather_full_status()["schedule"]

    def human(s):
        print("=" * 75)
        print("⏰ Daily Automation & GitHub Auto-Pull Schedule")
        print("=" * 75)
        print(f"Daily Run Time          : {s['formatted_time']}")
        print(f"LaunchAgent Status      : {'🟢 Active' if s['daemon_loaded'] else '🔴 Inactive'}")
        print(f"GitHub Auto-Pull        : {'✅ ENABLED' if s['auto_pull'] else '❌ DISABLED'}")
        print(f"Auto-Rerun Setup        : {'✅ ENABLED' if s['rerun_playbook'] else '❌ DISABLED'}")
        print(f"Daily Disk Cleanup      : {'✅ ENABLED' if s['include_cleanup'] else '❌ DISABLED'}")
        print(f"Daily Software Updates  : {'✅ ENABLED' if s['include_updates'] else '❌ DISABLED'}")
        print("=" * 75)

    emit(args, status, human=human)
    return rc


# --------------------------------------------------------------------------
# logs / runs
# --------------------------------------------------------------------------
HISTORY_COLUMNS = ["run_id", "status", "playbook", "duration_seconds", "channel", "dry_run", "started_at"]


def _human_history(hist):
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


def follow_log(args, run_id=None, poll_seconds=1.0, max_seconds=None):
    """Tail a run's log until it completes. Returns the exit code for that run."""
    offset = 0
    started = time.time()
    mode = output_mode(args)
    chunks = []
    while True:
        chunk = get_log_chunk(run_id, offset)
        if chunk["content"]:
            if mode == "json":
                chunks.append(chunk["content"])
            elif not is_quiet(args):
                sys.stdout.write(chunk["content"])
                sys.stdout.flush()
        offset = chunk["offset"]
        if chunk["done"]:
            break
        if max_seconds is not None and time.time() - started > max_seconds:
            break
        time.sleep(poll_seconds)
    if mode == "json":
        print(json.dumps(dict(chunk, content="".join(chunks)), indent=2, default=str))
    if chunk["status"] == "unknown":
        raise CLIError(f"Unknown run ID '{run_id}'.")
    return EXIT_OK if chunk.get("success") in (True, None) and chunk["status"] != "failed" else EXIT_FAILURE


def cmd_logs(args):
    if getattr(args, "history", False):
        hist = get_run_history(limit=getattr(args, "limit", 20))
        emit(args, hist, human=_human_history, plain=lambda h: print_rows(h, HISTORY_COLUMNS))
        return EXIT_OK

    if getattr(args, "follow", False):
        return follow_log(args, run_id=getattr(args, "run_id", None))

    log_data = get_log_content(
        run_id=getattr(args, "run_id", None),
        tail_lines=getattr(args, "tail", 100),
    )

    def human(d):
        print("=" * 80)
        print(f"📄 Log Output ({d.get('log_file') or 'N/A'})")
        print("=" * 80)
        print(d.get("content", ""))

    emit(args, log_data, human=human, plain=lambda d: print(d.get("content", ""), end=""))
    return EXIT_OK


def cmd_runs(args):
    action = getattr(args, "action", "list") or "list"
    if action == "active":
        runs = get_active_runs()
    else:
        runs = get_run_history(limit=getattr(args, "limit", 20))
    emit(args, runs, human=_human_history, plain=lambda h: print_rows(h, HISTORY_COLUMNS))
    return EXIT_OK


# --------------------------------------------------------------------------
# gui / tui
# --------------------------------------------------------------------------
def cmd_gui(args):
    from gui.server import start_gui_server

    start_gui_server(
        host=getattr(args, "host", "127.0.0.1"),
        port=getattr(args, "port", 8765),
        open_browser=not getattr(args, "no_browser", False),
    )
    return EXIT_OK


def cmd_tui(args):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise CLIError("the TUI needs an interactive terminal; use a subcommand for scripting (see bushel --help).")
    from tui import main as tui_main

    tui_main()
    return EXIT_OK


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------
def _output_parent(suppress):
    """Shared output flags. Subcommands use SUPPRESS defaults so a flag given before the subcommand survives."""
    p = argparse.ArgumentParser(add_help=False)
    d = (lambda v: argparse.SUPPRESS) if suppress else (lambda v: v)
    p.add_argument("--json", action="store_true", default=d(False), help="Output structured JSON")
    p.add_argument("--plain", action="store_true", default=d(False), help="Stable tab-separated output, no emoji")
    p.add_argument("-q", "--quiet", action="store_true", default=d(False), help="Suppress non-essential output")
    return p


def build_parser():
    common = _output_parent(suppress=True)
    parser = argparse.ArgumentParser(
        prog="bushel",
        description="🍎 Bushel — macOS blueprint provisioning, maintenance, channels & disk cleanup.",
        epilog="Exit codes: 0 ok, 1 failure, 2 usage error, 3 environment error. "
        "Run without arguments in a terminal to open the TUI.",
        parents=[_output_parent(suppress=False)],
    )
    subparsers = parser.add_subparsers(dest="subcommand", metavar="COMMAND")

    def add(name, help_text, func, aliases=()):
        p = subparsers.add_parser(name, help=help_text, parents=[common], aliases=list(aliases))
        p.set_defaults(func=func)
        return p

    add("status", "Show system, last run, channel, brew, schedule and disk status", cmd_status)

    p = add("run", "Run the full playbook (site.yml) or a chosen playbook", cmd_run, aliases=("apply",))
    p.add_argument("--playbook", "-p", default="site.yml", help="site (default), setup, cleanup, update, schedule")
    p.add_argument("--pull", action="store_true", help="Sync the active release channel from GitHub first")
    p.add_argument("--tags", help="Comma-separated Ansible tags")
    p.add_argument("--dry-run", action="store_true", help="Preview without making changes")

    p = add("setup", "Run the brand-new MacBook blueprint setup playbook", cmd_setup)
    p.add_argument("--core", action="store_true", help="Core blueprint roles")
    p.add_argument("--shell", action="store_true", help="Oh My Zsh, Powerlevel10k & Nerd Fonts")
    p.add_argument("--languages", action="store_true", help="Programming languages")
    p.add_argument("--vscode", action="store_true", help="VS Code & extensions")
    p.add_argument("--podman", action="store_true", help="Podman container engine")
    p.add_argument("--optional", action="store_true", help="Install enabled optional catalog apps")
    p.add_argument("--item", action="append", metavar="ID", help="Core item ID(s) to provision (see `bushel blueprint`)")
    p.add_argument("--tags", help="Comma-separated Ansible tags")
    p.add_argument("--dry-run", action="store_true", help="Preview without making changes")

    add("blueprint", "List core blueprint items and VS Code extension status", cmd_blueprint)
    add("storage", "List cleanable storage categories and their sizes", cmd_storage)

    p = add("cleanup", "Run safe disk cleanup", cmd_cleanup)
    p.add_argument("--category", "-c", action="append", metavar="TAG", help="Category tag(s) to clean (see `bushel storage`)")
    p.add_argument("--tags", help="Comma-separated cleanup tags")
    p.add_argument("--dry-run", action="store_true", help="Preview cleanup without deleting")
    p.add_argument("--report", action="store_true", help="Generate the HTML storage report afterwards")
    p.add_argument("--no-open", action="store_true", help="Don't open the report in a browser")

    p = add("report", "Generate the HTML disk usage report", cmd_report)
    p.add_argument("--open", action="store_true", help="Open the report in the default browser")

    p = add("update", "Run software upgrades", cmd_update)
    p.add_argument("targets", nargs="*", metavar="TARGET", help="brew, mas, msupdate, pipx, uv, node, gh, system, aliases, or all")
    p.add_argument("--list-targets", action="store_true", help="List available upgrade targets")
    p.add_argument("--check-outdated", action="store_true", help="Scan for outdated software instead of upgrading")
    p.add_argument("--dry-run", action="store_true", help="Preview without making changes")

    add("outdated", "Scan package managers for outdated software", cmd_outdated)

    p = add("optional", "Manage the optional software catalog", cmd_optional)
    p.add_argument("action", nargs="?", default="list", choices=["list", "enable", "disable", "install"])
    p.add_argument("packages", nargs="*", help="Optional package IDs")
    p.add_argument("--all", action="store_true", help="Apply enable/disable to every (filtered) package")
    p.add_argument("--filter", metavar="QUERY", help="Keyword filter for list or --all")
    p.add_argument("--dry-run", action="store_true", help="Preview install")

    p = add("brew-autoupdate", "Control Homebrew automatic updates", cmd_brew_autoupdate)
    p.add_argument("action", nargs="?", default="status", choices=["status", "enable", "disable"])
    p.add_argument("--interval", type=int, help="Interval in seconds (min 3600)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--greedy", action="store_true", help="Enable greedy cask upgrades")
    g.add_argument("--no-greedy", action="store_true", help="Disable greedy cask upgrades")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--prune", action="store_true", help="Prune old caches after upgrades")
    g.add_argument("--no-prune", action="store_true", help="Don't prune old caches")
    p.add_argument("--native-tap", action="store_true", help="Also sync the homebrew/autoupdate tap daemon")

    p = add("channel", "Manage release channels (stable, test, edge) & GitHub sync", cmd_channel)
    p.add_argument("action", nargs="?", default="status", choices=["status", "list", "set", "sync"])
    p.add_argument("channel_name", nargs="?", help="stable, test or edge")
    p.add_argument("--rerun", action="store_true", help="Rerun the setup playbook after syncing")
    p.add_argument("--dry-run", action="store_true", help="Dry-run the sync")

    p = add("schedule", "Configure the daily LaunchAgent & scheduled auto-pull/rerun", cmd_schedule)
    p.add_argument("--time", help="Daily run time (09:00, 14:30, 8pm)")
    p.add_argument("--auto-pull", choices=["on", "off"], help="Scheduled GitHub channel pull")
    p.add_argument("--rerun", choices=["on", "off"], help="Rerun setup after a scheduled pull")
    p.add_argument("--cleanup", choices=["on", "off"], help="Daily disk cleanup")
    p.add_argument("--updates", choices=["on", "off"], help="Daily software updates")
    p.add_argument("--reload", action="store_true", help="Re-render and reload the LaunchAgent")
    p.add_argument("--unload", action="store_true", help="Unload/disable the LaunchAgent")
    p.add_argument("--show-log", action="store_true", help="Show the scheduled daemon's log")
    p.add_argument("--lines", type=int, default=25, help="Lines for --show-log (default 25)")

    p = add("logs", "View playbook logs & run history", cmd_logs)
    p.add_argument("--history", action="store_true", help="Show the run history table")
    p.add_argument("--last", action="store_true", help="Show the most recent run (default)")
    p.add_argument("--run-id", help="Show a specific run")
    p.add_argument("--follow", "-f", action="store_true", help="Stream the log until the run finishes")
    p.add_argument("--tail", type=int, default=100, help="Trailing lines to show (default 100)")
    p.add_argument("--limit", type=int, default=20, help="History records (default 20)")

    p = add("runs", "List playbook runs (all or currently active)", cmd_runs)
    p.add_argument("action", nargs="?", default="list", choices=["list", "active"])
    p.add_argument("--limit", type=int, default=20, help="Records to show (default 20)")

    p = add("gui", "Launch the local web/desktop GUI", cmd_gui)
    p.add_argument("--host", default="127.0.0.1", help="Host (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="Port (default 8765)")
    p.add_argument("--no-browser", action="store_true", help="Don't open a browser window")

    add("tui", "Launch the interactive terminal UI", cmd_tui)

    backup_cli.register(subparsers, common, {
        "emit": emit, "info": info, "err": err, "CLIError": CLIError, "output_mode": output_mode,
        "is_quiet": is_quiet, "split": _split_multi,
        "EXIT_OK": EXIT_OK, "EXIT_FAILURE": EXIT_FAILURE, "EXIT_USAGE": EXIT_USAGE, "EXIT_ENV": EXIT_ENV,
    })

    return parser


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        # argparse exits 2 on usage errors and 0 for --help; keep those codes.
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    try:
        if not hasattr(args, "func"):
            return cmd_status(args)
        return args.func(args)
    except CLIError as e:
        err(str(e))
        return e.code
    except BrokenPipeError:
        # e.g. `bushel logs --history | head`
        try:
            sys.stdout = open(os.devnull, "w")
        except Exception:
            pass
        return EXIT_OK
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
