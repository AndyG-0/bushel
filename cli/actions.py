#!/usr/bin/env python3
"""
Front-end-agnostic Bushel operations shared by the CLI, TUI and GUI.

Everything here returns plain data (dicts/lists) and never prints, so each
front end can render the same result in its own way.
"""

import copy
import os
import shutil
import subprocess
import sys

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

from disk_scanner import get_disk_summary, get_category_sizes  # noqa: E402
from state_manager import (  # noqa: E402
    get_bushel_env,
    get_reports_dir,
    get_last_run_status,
)
from catalog import (  # noqa: E402
    get_full_catalog_summary,
    set_enabled_optional_ids,
    OPTIONAL_CATALOG_ITEMS,
    CORE_BLUEPRINT_ITEMS,
)
from channel_manager import get_channel_status  # noqa: E402
from brew_manager import get_brew_autoupdate_settings  # noqa: E402
from schedule_manager import (  # noqa: E402
    get_current_schedule,
    format_schedule_time,
    is_launchagent_loaded,
)

SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")
ALLOWED_PLAYBOOKS = ("site.yml", "setup.yml", "cleanup.yml", "update.yml", "schedule.yml")

# --------------------------------------------------------------------------
# Upgrades
# --------------------------------------------------------------------------
UPGRADE_TARGETS = [
    {
        "id": "brew",
        "tags": ["brew", "casks"],
        "name": "🍺 Homebrew Formulas & Greedy Casks",
        "desc": "Formulas, greedy casks (Chrome, VS Code, etc.) & autoremove",
        "selected": True,
    },
    {
        "id": "mas",
        "tags": ["mas"],
        "name": "🍎 Mac App Store Applications",
        "desc": "Updates for installed Mac App Store apps via mas-cli",
        "selected": True,
    },
    {
        "id": "msupdate",
        "tags": ["msupdate"],
        "name": "🏢 Standalone Applications (Microsoft AutoUpdate)",
        "desc": "Microsoft Office, Teams, Edge via MAU CLI",
        "selected": True,
    },
    {
        "id": "pipx",
        "tags": ["pipx"],
        "name": "🐍 Python pipx Packages",
        "desc": "Global isolated Python CLI tools (pipx upgrade-all)",
        "selected": True,
    },
    {
        "id": "uv",
        "tags": ["uv"],
        "name": "⚡ Astral uv Tools",
        "desc": "Global Python utilities managed by uv (uv tool upgrade --all)",
        "selected": True,
    },
    {
        "id": "node",
        "tags": ["npm", "pnpm"],
        "name": "📦 Node.js Global Packages (npm & pnpm)",
        "desc": "Global packages updated via npm update -g & pnpm update -g",
        "selected": True,
    },
    {
        "id": "gh",
        "tags": ["gh"],
        "name": "🐙 GitHub CLI Extensions",
        "desc": "GitHub CLI extensions (gh extension upgrade --all)",
        "selected": True,
    },
    {
        "id": "system",
        "tags": ["system"],
        "name": "🛡️  macOS Apple System & Security Updates",
        "desc": "Official macOS system updates & CLI tools (softwareupdate)",
        "selected": False,  # Off by default for safety
        "extra_vars": {"update_system_software": "true"},
    },
]

# Convenience aliases accepted by `bushel update <target>` (kept for backwards compatibility)
UPGRADE_ALIASES = {
    "apps": ["msupdate"],
    "devtools": ["pipx", "uv", "node", "gh"],
    "cli": ["pipx", "uv", "node", "gh"],
    "npm": ["node"],
    "pnpm": ["node"],
    "casks": ["brew"],
}


def get_upgrade_targets():
    """Return a fresh, mutable copy of the selectable upgrade targets."""
    return copy.deepcopy(UPGRADE_TARGETS)


def expand_upgrade_targets(names):
    """
    Expand target names/aliases into a de-duplicated list of upgrade target IDs.
    'all' (or an empty list) returns []: meaning "run update.yml without tags".
    Raises ValueError on an unknown name.
    """
    valid = {t["id"] for t in UPGRADE_TARGETS}
    ids = []
    for raw in names or []:
        name = str(raw).strip().lower()
        if not name:
            continue
        if name == "all":
            return []
        if name in valid:
            ids.append(name)
        elif name in UPGRADE_ALIASES:
            ids.extend(UPGRADE_ALIASES[name])
        else:
            choices = sorted(valid | set(UPGRADE_ALIASES) | {"all"})
            raise ValueError(f"Unknown upgrade target '{raw}'. Choose from: {', '.join(choices)}")
    return list(dict.fromkeys(ids))


def resolve_upgrade(target_ids):
    """
    Map upgrade target IDs to (tags, extra_vars) for update.yml.
    An empty list means "everything" -> (None, None).
    """
    if not target_ids:
        return None, None
    by_id = {t["id"]: t for t in UPGRADE_TARGETS}
    tags = []
    extra_vars = {}
    for tid in target_ids:
        target = by_id.get(tid)
        if not target:
            raise ValueError(f"Unknown upgrade target '{tid}'.")
        tags.extend(target["tags"])
        extra_vars.update(target.get("extra_vars", {}))
    return list(dict.fromkeys(tags)), (extra_vars or None)


# --------------------------------------------------------------------------
# Outdated software scan
# --------------------------------------------------------------------------
MSUPDATE_PATH = "/Library/Application Support/Microsoft/MAU2.0/Microsoft AutoUpdate.app/Contents/MacOS/msupdate"


def _run_capture(cmd, timeout):
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (res.stdout or "") + ("" if res.stdout.strip() else (res.stderr or ""))


def _scan_entry(entry_id, name, kind="outdated"):
    return {
        "id": entry_id,
        "name": name,
        "kind": kind,  # "outdated" = lists pending updates; "installed" = lists installed tools
        "available": False,
        "up_to_date": None,
        "items": [],
        "raw": "",
        "error": None,
    }


def scan_outdated():
    """
    Scan package managers for outdated software.
    Returns a list of per-manager dicts (see ``_scan_entry``).
    """
    results = []

    # 1. Homebrew
    e = _scan_entry("brew", "Homebrew Formulae & Casks (brew outdated --greedy)")
    if shutil.which("brew"):
        e["available"] = True
        try:
            out = subprocess.run(["brew", "outdated", "--greedy"], capture_output=True, text=True, timeout=60).stdout
            e["raw"] = out
            e["items"] = [ln for ln in out.splitlines() if ln.strip()]
            e["up_to_date"] = not e["items"]
        except Exception as ex:
            e["error"] = str(ex)
    results.append(e)

    # 2. Mac App Store
    e = _scan_entry("mas", "Mac App Store (mas outdated)")
    if shutil.which("mas"):
        e["available"] = True
        try:
            out = subprocess.run(["mas", "outdated"], capture_output=True, text=True, timeout=30).stdout
            e["raw"] = out
            e["items"] = [ln for ln in out.splitlines() if ln.strip()]
            e["up_to_date"] = not e["items"]
        except Exception as ex:
            e["error"] = str(ex)
    results.append(e)

    # 3. Microsoft AutoUpdate
    e = _scan_entry("msupdate", "Microsoft Apps (msupdate --list)")
    if os.path.exists(MSUPDATE_PATH):
        e["available"] = True
        try:
            out = subprocess.run([MSUPDATE_PATH, "--list"], capture_output=True, text=True, timeout=30).stdout
            e["raw"] = out
            if "No updates available" in out or not out.strip():
                e["up_to_date"] = True
            else:
                e["up_to_date"] = False
                e["items"] = [ln for ln in out.splitlines() if ln.strip()]
        except Exception as ex:
            e["error"] = str(ex)
    results.append(e)

    # 4/5. pipx & uv (list installed tools; upgrade-all updates them)
    for tool_id, name, cmd in (
        ("pipx", "Python pipx Packages (pipx list --short)", ["pipx", "list", "--short"]),
        ("uv", "Astral uv Tools (uv tool list)", ["uv", "tool", "list"]),
    ):
        e = _scan_entry(tool_id, name, kind="installed")
        if shutil.which(cmd[0]):
            e["available"] = True
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
                e["raw"] = out
                e["items"] = [ln for ln in out.splitlines() if ln.strip()]
            except Exception as ex:
                e["error"] = str(ex)
        results.append(e)

    # 6. macOS softwareupdate
    e = _scan_entry("system", "macOS System Software (softwareupdate -l)")
    if shutil.which("softwareupdate"):
        e["available"] = True
        try:
            res = subprocess.run(["softwareupdate", "-l"], capture_output=True, text=True, timeout=60)
            combined = (res.stdout or "") + (res.stderr or "")
            e["raw"] = combined
            if "No new software available" in combined:
                e["up_to_date"] = True
            else:
                e["up_to_date"] = False
                e["items"] = [ln.strip() for ln in combined.splitlines() if ln.strip().startswith("*")]
        except Exception as ex:
            e["error"] = str(ex)
    results.append(e)

    return results


def format_outdated_report(results):
    """Render scan_outdated() results as the human-readable report used by the CLI and TUI."""
    icons = {"brew": "🍺", "mas": "🍎", "msupdate": "🏢", "pipx": "🐍", "uv": "⚡", "system": "🛡️"}
    lines = ["", "=" * 75, "🔍 OUTDATED SOFTWARE & PACKAGES", "=" * 75, ""]
    for idx, r in enumerate(results, 1):
        lines.append(f"{icons.get(r['id'], '•')} {idx}. {r['name']}:")
        if not r["available"]:
            lines.append("   ℹ️ Not installed.")
        elif r["error"]:
            lines.append(f"   ⚠️ Check failed: {r['error']}")
        elif r["kind"] == "installed":
            lines.extend(f"   {it}" for it in r["items"]) if r["items"] else lines.append("   ℹ️ Nothing installed.")
        elif r["up_to_date"]:
            lines.append("   ✅ Up to date.")
        else:
            lines.extend(f"   {it}" for it in (r["items"] or r["raw"].splitlines()))
        lines.append("")
    lines.append("=" * 75)
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Blueprint & optional catalog
# --------------------------------------------------------------------------
def get_core_item_ids():
    return [it["id"] for it in CORE_BLUEPRINT_ITEMS]


def resolve_blueprint_tags(item_ids, items=None):
    """
    Map core blueprint item IDs to a de-duplicated setup.yml tag list. Raises ValueError on unknown IDs.
    ``items`` defaults to the core catalog; pass an already-loaded list to avoid re-reading it.
    """
    by_id = {it["id"]: it for it in (items if items is not None else CORE_BLUEPRINT_ITEMS)}
    tags = []
    for iid in item_ids:
        if iid not in by_id:
            raise ValueError(f"Unknown core blueprint item '{iid}'. Choose from: {', '.join(by_id)}")
        tags.extend(by_id[iid].get("tags", []))
    return list(dict.fromkeys(tags))


def filter_optional_items(items, query):
    """Filter optional catalog items by a case-insensitive keyword (id, name, category, description)."""
    if not query:
        return list(items)
    q = query.lower()
    return [
        it
        for it in items
        if q in it["id"].lower()
        or q in it["name"].lower()
        or q in it.get("category", "").lower()
        or q in it.get("description", "").lower()
    ]


def set_optional_bulk(ids, enabled, current_enabled_ids):
    """
    Enable or disable many optional packages at once.
    ``current_enabled_ids`` is the currently-enabled set; returns the new enabled ID list.
    Raises ValueError on unknown IDs.
    """
    valid = {it["id"] for it in OPTIONAL_CATALOG_ITEMS}
    unknown = [i for i in ids if i not in valid]
    if unknown:
        raise ValueError(f"Unknown optional package(s): {', '.join(unknown)}")
    target = set(ids)
    new_ids = []
    for it in OPTIONAL_CATALOG_ITEMS:
        pid = it["id"]
        if pid in target:
            if enabled:
                new_ids.append(pid)
        elif pid in current_enabled_ids:
            new_ids.append(pid)
    set_enabled_optional_ids(new_ids)
    return new_ids


# --------------------------------------------------------------------------
# Storage & reports
# --------------------------------------------------------------------------
def get_cleanup_tags():
    return [c["tag"] for c in get_category_sizes(with_sizes=False)]


def validate_cleanup_tags(tags):
    valid = set(get_cleanup_tags()) | {"report"}
    unknown = [t for t in tags if t not in valid]
    if unknown:
        raise ValueError(f"Unknown cleanup category: {', '.join(unknown)}. Choose from: {', '.join(sorted(valid))}")
    return tags


def generate_report(open_browser=False):
    """Generate the HTML disk report. Returns {"ok", "path", "exit_code"}."""
    reports_dir = get_reports_dir()
    script = os.path.join(SCRIPTS_DIR, "generate_html_report.py")
    res = subprocess.run(
        [sys.executable, script, "--output-dir", reports_dir],
        cwd=WORKSPACE_DIR,
        capture_output=True,
        text=True,
    )
    path = os.path.join(reports_dir, "latest.html")
    ok = res.returncode == 0 and os.path.exists(path)
    if ok and open_browser:
        subprocess.run(["open", path])
    return {"ok": ok, "path": path, "exit_code": res.returncode, "output": (res.stdout or "") + (res.stderr or "")}


# --------------------------------------------------------------------------
# Playbook helpers
# --------------------------------------------------------------------------
def normalize_playbook(name):
    """Normalize and validate a playbook name ('site' -> 'site.yml'). Raises ValueError if not allowed."""
    pb = (name or "site.yml").strip()
    if not pb.endswith(".yml"):
        pb = f"{pb}.yml"
    if pb not in ALLOWED_PLAYBOOKS:
        raise ValueError(f"Invalid playbook '{name}'. Choose from: {', '.join(ALLOWED_PLAYBOOKS)}")
    return pb


def parse_tags(raw):
    """Accept a comma-separated string or a list and return a clean tag list (or None)."""
    if raw is None:
        return None
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = []
        for r in raw:
            items.extend(str(r).split(","))
    tags = [t.strip() for t in items if t and t.strip()]
    return tags or None


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------
def backup_summary():
    """Compact backup status for the Overview/status views (never raises)."""
    try:
        import backup_manager

        st = backup_manager.get_backup_status()
    except Exception as e:  # bad config etc. → show it, don't break `bushel status`
        return {"configured": False, "error": str(e), "destinations": []}
    dests = st["destinations"]
    try:
        import backup_setup

        cl = backup_setup.setup_checklist()
        setup_complete, next_step = cl["complete"], cl["next_step"]
    except Exception:
        setup_complete, next_step = False, None
    successes = [d["last_success"] for d in dests if d.get("last_success")]
    return {
        "configured": bool(dests),
        "state_source": st.get("state_source"),
        "error": st.get("config_error"),
        "schedule": st["schedule"]["description"],
        "schedule_loaded": st["schedule"]["loaded"],
        "passphrase_set": st["passphrase_set"],
        "running": st.get("running", False),
        "destinations": [{k: d[k] for k in ("name", "type", "enabled", "status", "last_success", "due")}
                         for d in dests],
        "oldest_last_success": min(successes) if len(successes) == len(dests) and successes else None,
        "any_due": any(d["due"] for d in dests if d["enabled"]),
        "setup_complete": setup_complete,
        "next_step": next_step,
    }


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
        "environment": get_bushel_env(),
        "workspace_dir": WORKSPACE_DIR,
        "reports_dir": get_reports_dir(),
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
        "backup": backup_summary(),
    }
