#!/usr/bin/env python3
"""
Interactive Terminal User Interface (TUI) for macOS Blueprint Setup, Maintenance,
Upgrades, Storage Reclamation, Optional Catalog, Release Channels, Brew Auto-Update & Logs.
Provides 100% feature parity with the Unified CLI (`cli/main.py`) and Web/Desktop GUI (`gui/server.py`).
"""

import os
import sys
import curses

# Ensure local cli modules can be imported
CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from disk_scanner import get_disk_summary, get_category_sizes, format_bytes
from state_manager import (
    get_bushel_env,
    get_reports_dir,
    get_last_run_status,
    get_run_history,
    get_log_content,
    execute_playbook,
)
from catalog import (
    get_full_catalog_summary,
    set_optional_package_enabled,
    set_enabled_optional_ids,
)
from channel_manager import (
    VALID_CHANNELS,
    get_channel_settings,
    get_channel_status,
    update_channel_settings,
    sync_channel,
)
from brew_manager import (
    get_brew_autoupdate_settings,
    update_brew_autoupdate_settings,
)

import schedule_manager as _sm  # noqa: E402
import actions  # noqa: E402
from schedule_manager import (  # noqa: E402,F401  (re-exported for backwards compatibility)
    LAUNCHAGENT_LABEL,
    PLIST_PATH,
    is_launchagent_loaded,
    parse_time_input,
    format_schedule_time,
    unload_schedule,
    get_daemon_log,
)
from actions import gather_full_status  # noqa: E402
import backup_config as bc  # noqa: E402
import backup_manager as bm  # noqa: E402
import backup_schedule as bs  # noqa: E402
import backup_setup as bsu  # noqa: E402
import backup_cli  # noqa: E402  (shared human summary printers)

PLAYBOOKS_DIR = os.path.join(WORKSPACE_DIR, "playbooks")
SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")


def get_current_schedule():
    """Read current schedule and task toggles from group_vars/all.yml (see schedule_manager)."""
    return _sm.get_current_schedule(vars_file=VARS_FILE)


def update_schedule_in_vars(hour=None, minute=None, cleanup_enabled=None, updates_enabled=None):
    """Persist schedule time and task toggles in group_vars/all.yml (see schedule_manager)."""
    return _sm.update_schedule_in_vars(hour, minute, cleanup_enabled, updates_enabled, vars_file=VARS_FILE)


def check_outdated_software():
    """Scan and print outdated software across package managers (shared with CLI & GUI)."""
    print("\n🔍 Scanning for outdated software & packages...")
    print(actions.format_outdated_report(actions.scan_outdated()))


def get_default_upgrade_targets():
    """Return default selectable software upgrade categories (shared with CLI & GUI)."""
    return actions.get_upgrade_targets()


class MacSuiteTUI:
    # Screen states (preserving original constants + full CLI parity screens)
    SCREEN_MAIN = "MAIN_MENU"
    SCREEN_STORAGE = "STORAGE"
    SCREEN_UPGRADES = "UPGRADES"
    SCREEN_BLUEPRINT = "BLUEPRINT"
    SCREEN_OPTIONAL = "OPTIONAL"
    SCREEN_CHANNELS = "CHANNELS"
    SCREEN_LOGS = "LOGS"
    SCREEN_OVERVIEW = "OVERVIEW"
    SCREEN_BACKUP = "BACKUP"

    MAIN_MENU_ITEMS = [
        {
            "key": "1",
            "screen": "UPGRADES",
            "title": "🔄 Upgrades & Software Maintenance",
            "desc": "Upgrade Homebrew, Mac App Store, Microsoft apps, and dev CLI tools (or dry-run/scan).",
            "badge": "Homebrew • MAS • Microsoft MAU • uv • pipx • npm • gh • System",
        },
        {
            "key": "2",
            "screen": "STORAGE",
            "title": "🧹 Storage & Safe Disk Reclamation",
            "desc": "Safely reclaim space from Lume VMs, Podman/Docker, Xcode DerivedData, caches & /tmp.",
            "badge": "Lume • Containers • Xcode • Dev Caches • /tmp • HTML Report",
        },
        {
            "key": "3",
            "screen": "BLUEPRINT",
            "title": "🛠️ Core Blueprint Setup & Provisioning",
            "desc": "Inspect & provision brand-new MacBook core roles: Shell, Fonts, Languages, VS Code, Podman.",
            "badge": "Oh My Zsh • Powerlevel10k • 10+ Languages • Podman • VS Code",
        },
        {
            "key": "4",
            "screen": "OPTIONAL",
            "title": "🧩 Optional Software Catalog",
            "desc": "Browse, search, enable/disable, and install optional GUI & CLI applications via Homebrew Cask.",
            "badge": "iTerm2 • kitty • Chrome • Claude • ChatGPT • LM Studio • Wireshark • 27+ Apps",
        },
        {
            "key": "5",
            "screen": "CHANNELS",
            "title": "📡 Release Channels, Brew Auto-Update & Scheduler",
            "desc": "Switch channels (stable/test/edge), sync GitHub tags, control Brew auto-update & daily schedule.",
            "badge": "Channels (stable/test/edge) • Brew Auto-Update • Daily LaunchAgent • Auto-Pull",
        },
        {
            "key": "6",
            "screen": "LOGS",
            "title": "📜 Playbook Execution Logs, Run History & Manual Run",
            "desc": "Inspect playbook run history & console logs, or trigger full playbook runs (site.yml).",
            "badge": "Run Ledger • Log Viewer • Full Playbook (site.yml) • Pull & Run • Dry-Run",
        },
        {
            "key": "7",
            "screen": "BACKUP",
            "title": "💾 Backup & Restore (New-Mac Migration)",
            "desc": "Targeted backup to NAS/folder/iCloud/OneDrive, encrypted secrets, catch-up schedule & restore.",
            "badge": "Destinations • Categories • Smart Workspaces • Excludes • Audit • Verify • Restore",
        },
    ]

    def __init__(self, stdscr):
        self.stdscr = stdscr
        self.current_screen = self.SCREEN_MAIN

        # Cursor & scroll positions for each screen
        self.menu_cursor = 0
        self.storage_cursor = 0
        self.upgrade_cursor = 0
        self.blueprint_cursor = 0
        self.blueprint_scroll = 0
        self.optional_cursor = 0
        self.optional_scroll = 0
        self.optional_filter = ""
        self.logs_cursor = 0
        self.logs_scroll = 0

        # Core data (fast initialization)
        self.disk_stats = get_disk_summary()
        self.storage_categories = get_category_sizes()
        self.upgrade_targets = get_default_upgrade_targets()

        # Lazy-loaded data for catalog, channels, and logs
        self.catalog_summary = None
        self.blueprint_selections = {}
        self.channel_status = None
        self.brew_settings = get_brew_autoupdate_settings()
        self.run_history = get_run_history(limit=20)
        self.current_log_data = None
        self.overview_status = None
        self.backup_data = None
        self.backup_cursor = 0

        # Status line message
        self.status_msg = "Use [↑/↓] or [1-7] to select, [0] Overview, [Enter] to open module, [M] Run Playbook, [Q] Quit."
        self.init_colors()

    def init_colors(self):
        try:
            curses.curs_set(0)
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)     # Header / accent / titles
            curses.init_pair(2, curses.COLOR_GREEN, -1)    # Success / selected / active
            curses.init_pair(3, curses.COLOR_YELLOW, -1)   # Warning / hotkeys / highlight text
            curses.init_pair(4, curses.COLOR_WHITE, curses.COLOR_BLUE)  # Highlight bar
            curses.init_pair(5, curses.COLOR_RED, -1)      # Danger / inactive / quit
            curses.init_pair(6, curses.COLOR_MAGENTA, -1)  # Special items / secondary accent
            curses.init_pair(7, curses.COLOR_WHITE, -1)    # Normal text
        except Exception:
            pass

    def _color_pair(self, pair_num):
        try:
            return curses.color_pair(pair_num)
        except Exception:
            return 0

    def _suspend_curses(self):
        try:
            curses.endwin()
        except Exception:
            pass

    def _resume_curses(self):
        try:
            self.stdscr.clear()
            curses.curs_set(0)
        except Exception:
            pass

    def _get_dimensions(self):
        try:
            dims = self.stdscr.getmaxyx()
            if isinstance(dims, tuple) and len(dims) == 2 and isinstance(dims[0], int) and isinstance(dims[1], int):
                return max(24, dims[0]), max(80, dims[1])
        except Exception:
            pass
        return 40, 120

    def _safe_addstr(self, y, x, text, attr=0):
        height, width = self._get_dimensions()
        if y < 0 or y >= height or x < 0 or x >= width:
            return
        max_len = width - x - 1
        if max_len <= 0:
            return
        clipped = str(text)[:max_len]
        try:
            self.stdscr.addstr(y, x, clipped, attr)
        except Exception:
            pass

    def ensure_catalog_loaded(self, force=False):
        if self.catalog_summary is None or force:
            self.catalog_summary = get_full_catalog_summary()
            for item in self.catalog_summary.get("core", []):
                if item["id"] not in self.blueprint_selections:
                    self.blueprint_selections[item["id"]] = True
        return self.catalog_summary

    def ensure_channel_loaded(self, force=False):
        if self.channel_status is None or force:
            self.channel_status = get_channel_status()
        self.brew_settings = get_brew_autoupdate_settings()
        return self.channel_status

    def refresh_logs_data(self):
        self.run_history = get_run_history(limit=20)
        if self.run_history:
            self.logs_cursor = min(self.logs_cursor, len(self.run_history) - 1)
            selected_run_id = self.run_history[self.logs_cursor].get("run_id")
            self.current_log_data = get_log_content(run_id=selected_run_id, tail_lines=100)
        else:
            self.logs_cursor = 0
            self.current_log_data = get_log_content(run_id=None, tail_lines=100)

    def get_filtered_optional_items(self):
        cat = self.ensure_catalog_loaded()
        items = cat.get("optional", [])
        if not self.optional_filter:
            return items
        q = self.optional_filter.lower()
        return [
            it for it in items
            if q in it["id"].lower()
            or q in it["name"].lower()
            or q in it.get("category", "").lower()
            or q in it.get("description", "").lower()
        ]

    # ==========================================================================
    # Screen 1: MAIN MENU (with full `bushel status` summary)
    # ==========================================================================
    def draw_main_menu(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()

        # 1. Header Banner
        header = " 🍎 Bushel — macOS Blueprint Setup, Maintenance, Channels & Disk Suite "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        # 2. System Status Box (Disk gauge + Daily Schedule + CLI Status Summary)
        disk = self.disk_stats
        gauge_y = 3
        meter_width = min(36, max(18, width - 52))
        filled = int((disk["percent_used"] / 100.0) * meter_width)
        bar = "█" * filled + "░" * (meter_width - filled)

        env_mode = "GLOBAL" if get_bushel_env() == "global" else "LOCAL"
        last_run = get_last_run_status()
        lr_badge = (
            "✅ PASS"
            if last_run.get("success") is True
            else ("❌ FAIL" if last_run.get("success") is False else "⚪ NEVER RUN")
        )
        lr_pb = last_run.get("playbook") or "N/A"
        ch_settings = get_channel_settings()
        brew_st = self.brew_settings or get_brew_autoupdate_settings()

        stat_line = (
            f"Disk: {disk['used']} / {disk['total']} ({disk['percent_used']}% used, {disk['free']} free)  "
            f"│ Mode: {env_mode} │ Channel: {ch_settings['channel'].upper()} │ Last Run: {lr_badge} ({lr_pb})"
        )
        self._safe_addstr(gauge_y, 4, stat_line, curses.A_BOLD)

        self._safe_addstr(gauge_y + 1, 4, "[")
        self._safe_addstr(gauge_y + 1, 5, bar[:filled], self._color_pair(3) | curses.A_BOLD)
        self._safe_addstr(gauge_y + 1, 5 + filled, bar[filled:], curses.A_DIM)
        self._safe_addstr(gauge_y + 1, 5 + meter_width, "]")

        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        tasks_summary = []
        if ch_settings.get("auto_pull"):
            tasks_summary.append("Pull")
        if ch_settings.get("rerun_playbook"):
            tasks_summary.append("Rerun")
        if sched_clean:
            tasks_summary.append("Clean")
        if sched_upd:
            tasks_summary.append("Update")
        tasks_str = "+".join(tasks_summary) if tasks_summary else "None"
        sched_status = (
            f"⏰ Daily: {format_schedule_time(sched_h, sched_m)} [{tasks_str}]"
            if loaded
            else "⏰ Daily Automation: Inactive"
        )
        sched_color = self._color_pair(2) if loaded else self._color_pair(5)
        brew_badge = f"🍺 Brew Auto-Update: {'ON' if brew_st.get('enabled') else 'OFF'}"

        self._safe_addstr(
            gauge_y + 1,
            5 + meter_width + 3,
            f"[{sched_status}]  [{brew_badge}]",
            sched_color | curses.A_BOLD,
        )

        # 3. Main Menu Items Section
        menu_y = gauge_y + 3
        self._safe_addstr(
            menu_y,
            4,
            "── Modules (100% CLI & GUI Feature Parity) ─────────────────────────────────────────────────────",
            self._color_pair(1),
        )

        curr_y = menu_y + 1
        avail_rows = height - curr_y - 4
        compact_mode = avail_rows < len(self.MAIN_MENU_ITEMS) * 3

        for idx, item in enumerate(self.MAIN_MENU_ITEMS):
            if curr_y >= height - 4:
                break
            is_selected = idx == self.menu_cursor
            prefix = f" [{item['key']}] "
            title_line = f"{prefix} {item['title']:<58}"

            if is_selected:
                self._safe_addstr(curr_y, 4, f" > {title_line}", self._color_pair(4) | curses.A_BOLD)
            else:
                self._safe_addstr(curr_y, 4, f"   {prefix}", self._color_pair(3) | curses.A_BOLD)
                self._safe_addstr(curr_y, 4 + len(prefix) + 3, item["title"], curses.A_BOLD)

            if not compact_mode:
                desc_line = f"      {item['desc']}"
                self._safe_addstr(
                    curr_y + 1,
                    4,
                    desc_line,
                    curses.A_DIM if not is_selected else self._color_pair(3),
                )
                badge_line = f"      🏷️  {item['badge']}"
                self._safe_addstr(curr_y + 2, 4, badge_line, self._color_pair(6))
                curr_y += 3
            else:
                curr_y += 2

        # 4. Global Actions / Shortcuts
        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Quick Actions & Global Shortcuts ────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = (
            "[0/O] Overview  [1-7] Open Module  [M] Run Playbook  [S] Scheduler  "
            "[R] HTML Report  [G] Launch GUI  [Q] Quit"
        )
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        # 5. Status Line
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 0: OVERVIEW (same KPIs as the GUI overview & `bushel status`)
    # ==========================================================================
    def ensure_overview_loaded(self, force=False):
        if self.overview_status is None or force:
            self.overview_status = gather_full_status()
        return self.overview_status

    def draw_overview_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        st = self.ensure_overview_loaded()

        header = " 📊 Bushel Overview (bushel status / GUI Overview) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        lr = st["last_run"]
        ch = st["channel"]
        br = st["brew_autoupdate"]
        sc = st["schedule"]
        cs = st["catalog_summary"]
        dk = st["disk"]

        if lr.get("status") == "running":
            lr_badge, lr_color = "🔄 RUNNING", self._color_pair(3)
        elif lr.get("success") is True:
            lr_badge, lr_color = "✅ SUCCESS", self._color_pair(2)
        elif lr.get("success") is False:
            lr_badge, lr_color = "❌ FAILED", self._color_pair(5)
        else:
            lr_badge, lr_color = "⚪ NEVER RUN", curses.A_DIM

        cards = [
            (
                "Last Playbook Run",
                f"{lr_badge}  {lr.get('playbook') or 'N/A'}",
                f"{lr.get('completed_at') or lr.get('started_at') or ''}"
                + (f"  ({lr.get('duration_seconds')}s)" if lr.get("duration_seconds") is not None else ""),
                lr_color,
            ),
            (
                "Release Channel",
                f"{ch['active_channel'].upper()} → {ch['target_tag']}",
                f"git: {ch['git'].get('branch')} @ {ch['git'].get('commit')}",
                self._color_pair(6),
            ),
            (
                "Core Blueprint",
                f"{cs['core_installed']} / {cs['core_total']} installed",
                "",
                self._color_pair(2) if cs["core_installed"] == cs["core_total"] else self._color_pair(3),
            ),
            (
                "Optional Catalog",
                f"{cs['optional_installed']} installed, {cs['optional_enabled']} enabled",
                f"of {cs['optional_total']} available",
                self._color_pair(1),
            ),
            (
                "Brew Auto-Update",
                "ENABLED" if br["enabled"] else "DISABLED",
                f"every {br['interval_seconds']}s, greedy casks {'ON' if br['greedy_casks'] else 'OFF'}",
                self._color_pair(2) if br["enabled"] else self._color_pair(5),
            ),
            (
                "Daily Scheduler",
                ("🟢 ACTIVE" if sc["daemon_loaded"] else "🔴 INACTIVE") + f" @ {sc['formatted_time']}",
                "Pull {} · Rerun {} · Clean {} · Updates {}".format(
                    *("ON" if sc[k] else "OFF" for k in ("auto_pull", "rerun_playbook", "include_cleanup", "include_updates"))
                ),
                self._color_pair(2) if sc["daemon_loaded"] else self._color_pair(5),
            ),
        ]
        bk = st.get("backup")
        if bk is not None:
            cards.append(("Backup", *self._backup_kpi(bk)))

        y = 3
        env_label = "GLOBAL INSTALL" if st.get("environment") == "global" else "LOCAL DEV / ISOLATED TEST"
        self._safe_addstr(y, 4, f"Mode: {env_label}  ({st.get('workspace_dir')})", curses.A_DIM)
        y += 2
        for title, value, sub, color in cards:
            if y >= height - 6:
                break
            self._safe_addstr(y, 4, f"{title:<20}", curses.A_BOLD)
            self._safe_addstr(y, 26, value, color | curses.A_BOLD)
            if sub:
                self._safe_addstr(y + 1, 26, sub, curses.A_DIM)
            y += 3 if sub else 2

        # Disk usage bar
        if y < height - 4:
            meter_width = min(50, max(20, width - 40))
            filled = int((dk["percent_used"] / 100.0) * meter_width)
            self._safe_addstr(y, 4, f"{'Disk Capacity':<20}", curses.A_BOLD)
            self._safe_addstr(y, 26, "[")
            bar_color = self._color_pair(5) if dk["percent_used"] >= 90 else self._color_pair(3)
            self._safe_addstr(y, 27, "█" * filled, bar_color | curses.A_BOLD)
            self._safe_addstr(y, 27 + filled, "░" * (meter_width - filled), curses.A_DIM)
            self._safe_addstr(y, 27 + meter_width, f"] {dk['percent_used']}%")
            self._safe_addstr(y + 1, 26, f"{dk['used']} used / {dk['free']} free of {dk['total']}", curses.A_DIM)

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Overview Actions ────────────────────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        self._safe_addstr(
            actions_y + 1,
            4,
            "[R] Refresh  [M] Run Playbook  [Y] Sync Channel  [1-7] Open Module  [B] Back  [Q] Quit",
            curses.A_BOLD,
        )
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    def handle_overview_key(self, key):
        screens = {
            ord("1"): self.SCREEN_UPGRADES,
            ord("2"): self.SCREEN_STORAGE,
            ord("3"): self.SCREEN_BLUEPRINT,
            ord("4"): self.SCREEN_OPTIONAL,
            ord("5"): self.SCREEN_CHANNELS,
            ord("6"): self.SCREEN_LOGS,
            ord("7"): self.SCREEN_BACKUP,
        }
        if key in [ord("r"), ord("R")]:
            self.ensure_overview_loaded(force=True)
            self.status_msg = "Refreshed overview status."
        elif key in [ord("m"), ord("M")]:
            self.run_custom_playbook_prompt()
            self.ensure_overview_loaded(force=True)
        elif key in [ord("y"), ord("Y")]:
            self.run_channel_sync_interactive(rerun_playbook=False, dry_run=False)
            self.ensure_overview_loaded(force=True)
        elif key in screens:
            self._open_screen(screens[key])
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    # ==========================================================================
    # Screen 2: STORAGE / DISK CLEANUP SCREEN (`bushel cleanup`)
    # ==========================================================================
    def draw_storage_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()

        header = " 🧹 macOS Storage & Safe Disk Reclamation (bushel cleanup) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        disk = self.disk_stats
        gauge_y = 3
        meter_width = min(50, max(20, width - 35))
        filled = int((disk["percent_used"] / 100.0) * meter_width)
        bar = "█" * filled + "░" * (meter_width - filled)

        stat_line = f"Disk: {disk['used']} used / {disk['free']} free of {disk['total']} ({disk['percent_used']}%)"
        self._safe_addstr(gauge_y, 4, stat_line, curses.A_BOLD)

        self._safe_addstr(gauge_y + 1, 4, "[")
        self._safe_addstr(gauge_y + 1, 5, bar[:filled], self._color_pair(3) | curses.A_BOLD)
        self._safe_addstr(gauge_y + 1, 5 + filled, bar[filled:], curses.A_DIM)
        self._safe_addstr(gauge_y + 1, 5 + meter_width, "]")

        selected_size = sum(c.get("size_bytes", 0) for c in self.storage_categories if c["selected"])
        reclaim_str = f"Selected to Clean: {format_bytes(selected_size)}"

        self._safe_addstr(gauge_y + 3, 4, "── Reclaimable Categories & Clean Targets ─────── ", self._color_pair(1))
        self._safe_addstr(gauge_y + 3, 52, f"[{reclaim_str}]", self._color_pair(2) | curses.A_BOLD)

        start_y = gauge_y + 5
        for i, cat in enumerate(self.storage_categories):
            y = start_y + i
            if y >= height - 5:
                break

            checkbox = "[✓]" if cat["selected"] else "[ ]"
            line = f" {checkbox} {cat['name']:<55} {cat['size_human']:>10} "

            if i == self.storage_cursor:
                self._safe_addstr(y, 4, line, self._color_pair(4) | curses.A_BOLD)
            else:
                color = self._color_pair(2) if cat["selected"] else curses.A_DIM
                self._safe_addstr(y, 4, f" {checkbox} ", color | curses.A_BOLD)
                self._safe_addstr(y, 9, f"{cat['name']:<55}", curses.A_NORMAL)
                self._safe_addstr(y, 65, f"{cat['size_human']:>10}", self._color_pair(3) | curses.A_BOLD)

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Actions ─────────────────────────────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = "[C/Enter] Clean Selected  [D] Dry-Run  [A] Toggle All  [Z] Rescan Sizes  [R] HTML Report  [B] Back  [Q] Quit"
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 3: UPGRADE & SOFTWARE MAINTENANCE SCREEN (`bushel update`)
    # ==========================================================================
    def draw_upgrade_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()

        header = " 🔄 macOS Software & Package Upgrade Center (bushel update) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        sched_text = (
            f"⏰ Daily Automation: {format_schedule_time(sched_h, sched_m)}"
            if (loaded and sched_upd)
            else "⏰ Daily Updates: Disabled / Off"
        )
        sched_color = self._color_pair(2) if (loaded and sched_upd) else self._color_pair(5)

        banner_y = 3
        self._safe_addstr(
            banner_y,
            4,
            "Ecosystems: Homebrew • App Store • Microsoft MAU • pipx • uv • npm/pnpm • gh • macOS",
            curses.A_BOLD,
        )
        self._safe_addstr(banner_y + 1, 4, f"[{sched_text}]", sched_color | curses.A_BOLD)

        selected_count = sum(1 for t in self.upgrade_targets if t["selected"])
        total_count = len(self.upgrade_targets)
        count_str = f"Selected: {selected_count} of {total_count} targets"

        self._safe_addstr(banner_y + 3, 4, "── Software Upgrade Targets ───────────────────── ", self._color_pair(1))
        self._safe_addstr(banner_y + 3, 52, f"[{count_str}]", self._color_pair(2) | curses.A_BOLD)

        start_y = banner_y + 5
        for i, target in enumerate(self.upgrade_targets):
            y = start_y + i
            if y >= height - 5:
                break

            checkbox = "[✓]" if target["selected"] else "[ ]"
            desc_width = max(10, width - 62)
            line = f" {checkbox} {target['name']:<48} {target['desc'][:desc_width]} "

            if i == self.upgrade_cursor:
                self._safe_addstr(y, 4, line, self._color_pair(4) | curses.A_BOLD)
            else:
                color = self._color_pair(2) if target["selected"] else curses.A_DIM
                self._safe_addstr(y, 4, f" {checkbox} ", color | curses.A_BOLD)
                self._safe_addstr(y, 9, f"{target['name']:<48}", curses.A_NORMAL)
                self._safe_addstr(y, 58, target["desc"][:desc_width], curses.A_DIM)

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Actions ─────────────────────────────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = (
            "[U/Enter] Upgrade Selected  [D] Dry-Run  [S] Scan Outdated  "
            "[A] Toggle All  [B] Back  [Q] Quit"
        )
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 4: CORE BLUEPRINT SETUP SCREEN (`bushel setup`)
    # ==========================================================================
    def draw_blueprint_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        cat = self.ensure_catalog_loaded()
        core_items = cat.get("core", [])
        vscode_exts = cat.get("vscode_extensions", [])

        header = " 🛠️  Core Blueprint Setup & Provisioning (bushel setup) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        ext_inst = sum(1 for e in vscode_exts if e.get("installed"))
        summary_line = (
            f"Core Blueprint: {cat['core_installed_count']} / {cat['core_total_count']} installed  │  "
            f"VS Code Extensions: {ext_inst} / {len(vscode_exts)} installed"
        )
        self._safe_addstr(3, 4, summary_line, self._color_pair(2) | curses.A_BOLD)
        self._safe_addstr(
            4,
            4,
            "Quick Role Presets: [1] --core  [2] --shell  [3] --languages  [4] --vscode  [5] --podman  [6] --optional  [F] All",
            self._color_pair(6),
        )

        selected_count = sum(1 for it in core_items if self.blueprint_selections.get(it["id"], True))
        self._safe_addstr(
            6,
            4,
            f"── Core Blueprint Components (Selected: {selected_count}/{len(core_items)}) ─────────────────────────",
            self._color_pair(1),
        )

        start_y = 7
        max_rows = max(5, height - start_y - 5)
        if self.blueprint_cursor < self.blueprint_scroll:
            self.blueprint_scroll = self.blueprint_cursor
        elif self.blueprint_cursor >= self.blueprint_scroll + max_rows:
            self.blueprint_scroll = self.blueprint_cursor - max_rows + 1

        visible_items = core_items[self.blueprint_scroll : self.blueprint_scroll + max_rows]
        for idx, item in enumerate(visible_items):
            real_idx = self.blueprint_scroll + idx
            y = start_y + idx
            sel = self.blueprint_selections.get(item["id"], True)
            checkbox = "[✓]" if sel else "[ ]"
            inst_badge = "✅ Installed" if item.get("installed") else "⚪ Missing  "
            tags_str = ",".join(item.get("tags", []))
            line = f" {checkbox} {inst_badge} │ {item['name']:<44} │ {item['category']:<22} [{tags_str}] "

            if real_idx == self.blueprint_cursor:
                self._safe_addstr(y, 4, line, self._color_pair(4) | curses.A_BOLD)
            else:
                cb_color = self._color_pair(2) if sel else curses.A_DIM
                inst_color = self._color_pair(2) if item.get("installed") else self._color_pair(3)
                self._safe_addstr(y, 4, f" {checkbox} ", cb_color | curses.A_BOLD)
                self._safe_addstr(y, 9, inst_badge, inst_color)
                self._safe_addstr(y, 22, f"│ {item['name']:<44} │ {item['category']:<22}", curses.A_NORMAL)
                self._safe_addstr(y, 93, f"[{tags_str}]", self._color_pair(6))

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Actions ─────────────────────────────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = (
            "[P/Enter] Provision Selected  [D] Dry-Run  [F] Full Setup  "
            "[1-7] Role Preset  [A] Toggle All  [R] Refresh  [B] Back"
        )
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 5: OPTIONAL SOFTWARE CATALOG SCREEN (`bushel optional`)
    # ==========================================================================
    def draw_optional_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        cat = self.ensure_catalog_loaded()
        filtered_items = self.get_filtered_optional_items()

        header = " 🧩 Optional Software Catalog (bushel optional) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        filter_badge = f" │ Filter: '{self.optional_filter}' ([X] Clear)" if self.optional_filter else " │ [/] Filter"
        summary_line = (
            f"Optional Apps: {cat['optional_installed_count']} installed, "
            f"{cat['optional_enabled_count']} enabled (of {cat['optional_total_count']} available){filter_badge}"
        )
        self._safe_addstr(3, 4, summary_line, self._color_pair(2) | curses.A_BOLD)
        self._safe_addstr(
            4,
            4,
            "── Package ID & Enable State ─────────────────────── Status ─────── Category & Description ─────",
            self._color_pair(1),
        )

        start_y = 5
        max_rows = max(5, height - start_y - 5)
        if filtered_items:
            self.optional_cursor = min(self.optional_cursor, len(filtered_items) - 1)
        else:
            self.optional_cursor = 0

        if self.optional_cursor < self.optional_scroll:
            self.optional_scroll = self.optional_cursor
        elif self.optional_cursor >= self.optional_scroll + max_rows:
            self.optional_scroll = self.optional_cursor - max_rows + 1

        visible_items = filtered_items[self.optional_scroll : self.optional_scroll + max_rows]
        if not visible_items:
            self._safe_addstr(start_y + 1, 6, "No optional packages match the current filter.", self._color_pair(3))

        for idx, item in enumerate(visible_items):
            real_idx = self.optional_scroll + idx
            y = start_y + idx
            en_str = "[✓ Enabled] " if item.get("enabled") else "[  Disabled]"
            inst_str = "✅ Installed" if item.get("installed") else "⚪ Not Inst "
            line = (
                f" {en_str} {item['id']:<22} │ {inst_str} │ "
                f"{item['name']:<24} ({item['category']}) - {item.get('description', '')}"
            )

            if real_idx == self.optional_cursor:
                self._safe_addstr(y, 4, line, self._color_pair(4) | curses.A_BOLD)
            else:
                en_color = self._color_pair(2) if item.get("enabled") else curses.A_DIM
                inst_color = self._color_pair(2) if item.get("installed") else self._color_pair(3)
                self._safe_addstr(y, 4, f" {en_str} ", en_color | curses.A_BOLD)
                self._safe_addstr(y, 18, f"{item['id']:<22} │ ", curses.A_BOLD)
                self._safe_addstr(y, 43, inst_str, inst_color)
                self._safe_addstr(
                    y,
                    56,
                    f" │ {item['name']:<24} ({item['category']})",
                    curses.A_NORMAL,
                )

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Actions ─────────────────────────────────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = (
            "[Space] Enable/Disable  [I/Enter] Install Enabled  [D] Dry-Run Install  "
            "[A] Toggle All  [/] Filter  [R] Refresh  [B] Back"
        )
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 6: CHANNELS, BREW AUTO-UPDATE & SCHEDULER (`channel`, `brew-autoupdate`, `schedule`)
    # ==========================================================================
    def draw_channels_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        ch = self.ensure_channel_loaded()
        br = self.brew_settings
        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        daemon_loaded = is_launchagent_loaded()

        header = " 📡 Release Channels, Homebrew Auto-Update & Daily Scheduler "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        # Section 1: Release Channels
        y = 3
        self._safe_addstr(
            y,
            4,
            "── 1. Release Channels (bushel channel) ────────────────────────────────────────────────────────",
            self._color_pair(1),
        )
        self._safe_addstr(
            y + 1,
            6,
            f"Active Channel : {ch['active_channel'].upper()} (Target Tag: {ch['target_tag']})  │  "
            f"Git: branch={ch['git']['branch']}, commit={ch['git']['commit']}, tag={ch['git']['tag']}",
            curses.A_BOLD,
        )
        self._safe_addstr(
            y + 2,
            6,
            f"Manifest URL   : {ch['manifest_url']} (Source: {ch['manifest_source']})",
            curses.A_DIM,
        )
        ch_row = y + 3
        for idx, ch_name in enumerate(VALID_CHANNELS):
            ch_info = ch.get("available_channels", {}).get(ch_name, {})
            is_act = ch_name == ch["active_channel"]
            marker = "👉" if is_act else "  "
            color = self._color_pair(2) | curses.A_BOLD if is_act else curses.A_NORMAL
            self._safe_addstr(
                ch_row + idx,
                6,
                f"{marker} [{idx + 1}] {ch_name:<8} -> tag: {ch_info.get('tag', 'N/A'):<14} │ {ch_info.get('description', '')}",
                color,
            )
        self._safe_addstr(
            ch_row + 3,
            6,
            "Channel Keys: [1] stable  [2] test  [3] edge  [C] Cycle  [Y] Sync Tag  [P] Sync & Rerun Setup  [D] Dry-Run Sync",
            self._color_pair(3),
        )

        # Section 2: Homebrew Auto-Update
        b_y = ch_row + 5
        self._safe_addstr(
            b_y,
            4,
            "── 2. Homebrew Auto-Update Controller (bushel brew-autoupdate) ─────────────────────────────────",
            self._color_pair(1),
        )
        en_badge = "✅ ENABLED" if br["enabled"] else "❌ DISABLED"
        gr_badge = "✅ ON (--greedy)" if br["greedy_casks"] else "❌ OFF"
        pr_badge = "✅ ON" if br["cleanup_prune_all"] else "❌ OFF"
        tap_badge = "🟢 Running" if br.get("native_autoupdate_running") else "⚪ Not Configured"
        self._safe_addstr(
            b_y + 1,
            6,
            f"Auto-Update: {en_badge}  │  Interval: {br['interval_seconds']}s  │  "
            f"Greedy Casks: {gr_badge}  │  Prune Cache: {pr_badge}  │  Native Tap: {tap_badge}",
            curses.A_BOLD,
        )
        self._safe_addstr(
            b_y + 2,
            6,
            "Brew Keys   : [W] Toggle Auto-Update  [G] Toggle Greedy Casks  [U] Toggle Prune  [I] Set Interval  [N] Sync Native Tap",
            self._color_pair(3),
        )

        # Section 3: Daily Automation & Scheduled GitHub Auto-Pull
        s_y = b_y + 4
        self._safe_addstr(
            s_y,
            4,
            "── 3. Daily Automation & GitHub Auto-Pull Schedule (bushel schedule) ───────────────────────────",
            self._color_pair(1),
        )
        d_badge = "🟢 Active" if daemon_loaded else "🔴 Inactive"
        ap_badge = "✅ ON" if ch["auto_pull"] else "❌ OFF"
        rr_badge = "✅ ON" if ch["rerun_playbook"] else "❌ OFF"
        cl_badge = "✅ ON" if sched_clean else "❌ OFF"
        up_badge = "✅ ON" if sched_upd else "❌ OFF"
        self._safe_addstr(
            s_y + 1,
            6,
            f"Daily Run Time: {format_schedule_time(sched_h, sched_m)}  │  LaunchAgent: {d_badge}",
            curses.A_BOLD,
        )
        self._safe_addstr(
            s_y + 2,
            6,
            f"Auto-Pull GitHub: {ap_badge}  │  Auto-Rerun Setup: {rr_badge}  │  "
            f"Daily Disk Cleanup: {cl_badge}  │  Daily Software Updates: {up_badge}",
            curses.A_BOLD,
        )
        self._safe_addstr(
            s_y + 3,
            6,
            "Schedule Keys: [T] Set Time  [A] Toggle Auto-Pull  [E] Toggle Rerun  [K] Toggle Cleanup  "
            "[V] Toggle Updates  [L] Reload  [X] Unload  [S] Prompt Menu",
            self._color_pair(3),
        )

        actions_y = height - 3
        self._safe_addstr(
            actions_y,
            4,
            "[R] Refresh Status    [B/Esc] Back to Main Menu    [Q] Quit",
            curses.A_BOLD,
        )
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 7: LOGS, RUN HISTORY & MANUAL PLAYBOOK RUN (`bushel logs` & `bushel run`)
    # ==========================================================================
    def draw_logs_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        if self.current_log_data is None:
            self.refresh_logs_data()

        header = " 📜 Playbook Execution History, Logs & Manual Run (bushel logs / bushel run) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)

        # Upper Pane: Run History Table
        self._safe_addstr(
            3,
            4,
            "── Playbook Execution History ([↑/↓] Select Run, [Enter/V] Full Log View) ──────────────────────",
            self._color_pair(1),
        )
        hist_rows = min(8, max(4, (height - 14) // 2))
        if not self.run_history:
            self._safe_addstr(4, 6, "No playbook runs recorded yet. Press [M] or [D] to run a playbook.", curses.A_DIM)
        else:
            start_idx = max(0, min(self.logs_cursor - hist_rows + 1, len(self.run_history) - hist_rows))
            if self.logs_cursor < start_idx:
                start_idx = self.logs_cursor
            visible_hist = self.run_history[start_idx : start_idx + hist_rows]
            for i, h in enumerate(visible_hist):
                real_idx = start_idx + i
                y = 4 + i
                badge = (
                    "✅ PASS"
                    if h.get("success") is True
                    else ("🔄 RUN " if h.get("status") == "running" else "❌ FAIL")
                )
                dry_tag = " [DRY]" if h.get("dry_run") else ""
                row_str = (
                    f" {h.get('run_id', 'N/A'):<22} │ {badge} │ {h.get('playbook', 'N/A') + dry_tag:<18} │ "
                    f"{h.get('duration_seconds', 0):>6}s │ ch:{h.get('channel', 'stable'):<6} │ {h.get('started_at', '')} "
                )
                if real_idx == self.logs_cursor:
                    self._safe_addstr(y, 4, row_str, self._color_pair(4) | curses.A_BOLD)
                else:
                    color = self._color_pair(2) if h.get("success") else self._color_pair(5)
                    self._safe_addstr(y, 4, row_str, color if h.get("success") is not None else curses.A_NORMAL)

        # Lower Pane: Log Output Preview
        log_y = 4 + hist_rows + 1
        log_file_label = (self.current_log_data or {}).get("log_file") or "N/A"
        self._safe_addstr(
            log_y,
            4,
            f"── Log Output Preview ({log_file_label}) ───────────────────────",
            self._color_pair(1),
        )
        log_lines = (self.current_log_data or {}).get("lines", [])
        avail_log_rows = max(3, height - log_y - 5)
        if not log_lines:
            content_str = (self.current_log_data or {}).get("content", "No log file found.")
            log_lines = content_str.splitlines() if content_str else ["No log file found."]

        tail_preview = log_lines[-avail_log_rows:]
        for idx, line in enumerate(tail_preview):
            self._safe_addstr(log_y + 1 + idx, 4, f"  {line}", curses.A_NORMAL)

        actions_y = height - 4
        self._safe_addstr(
            actions_y,
            4,
            "── Manual Playbook Run (bushel run) & Log Actions ──────────────────────────────────────────────",
            self._color_pair(1),
        )
        hk_str = (
            "[Enter/V] View Full Log  [M] Run site.yml  [D] Dry-Run site.yml  "
            "[P] Pull & Run  [W] Run Custom Playbook  [R] Refresh  [B] Back"
        )
        self._safe_addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Action Handlers: Playbook Execution & Interactive Submenus
    # ==========================================================================
    def run_ansible_playbook(
        self,
        playbook_name="site.yml",
        tags=None,
        extra_vars=None,
        dry_run=False,
        pull_first=False,
        return_label="dashboard",
    ):
        """Execute any playbook via state_manager.execute_playbook (recording status & history)."""
        self._suspend_curses()
        print("\n" + "=" * 75)
        if pull_first:
            print("📡 Syncing active release channel from GitHub before running playbook...")
            sync_res = sync_channel(rerun_playbook=False, dry_run=dry_run)
            for step in sync_res.get("steps", []):
                print(f"  • {step}")
            print("-" * 75)

        mode_str = "DRY-RUN / PREVIEW" if dry_run else "EXECUTING PLAYBOOK"
        tags_str = f" (tags: {', '.join(tags)})" if tags else ""
        print(f"🚀 {mode_str}: {playbook_name}{tags_str}")
        print("=" * 75 + "\n")

        ch = get_channel_settings().get("channel", "stable")
        rec = execute_playbook(
            playbook_name,
            tags=tags,
            extra_vars=extra_vars,
            dry_run=dry_run,
            stream_output=True,
            channel=ch,
        )

        print("\n" + "=" * 75)
        input(f"Press [Enter] to return to {return_label}...")
        self._resume_curses()
        return rec

    def run_ansible_cleanup(self, tags, dry_run=False):
        """Execute cleanup.yml playbook with selected tags."""
        rec = self.run_ansible_playbook(
            "cleanup.yml",
            tags=tags,
            dry_run=dry_run,
            return_label="Storage dashboard",
        )
        self.disk_stats = get_disk_summary()
        self.storage_categories = get_category_sizes()
        return rec

    def run_ansible_updates(self, selected_targets, dry_run=False):
        """Execute update.yml playbook with selected upgrade targets."""
        all_tags = []
        include_system = False

        for target in selected_targets:
            all_tags.extend(target.get("tags", []))
            if target.get("id") == "system":
                include_system = True

        tag_list = list(dict.fromkeys(all_tags))
        extra_vars = {"update_system_software": "true"} if include_system else None
        return self.run_ansible_playbook(
            "update.yml",
            tags=tag_list,
            extra_vars=extra_vars,
            dry_run=dry_run,
            return_label="Upgrades dashboard",
        )

    def run_ansible_setup(self, tags=None, dry_run=False):
        """Execute setup.yml playbook with optional tags or role presets."""
        rec = self.run_ansible_playbook(
            "setup.yml",
            tags=tags,
            dry_run=dry_run,
            return_label="Blueprint dashboard",
        )
        self.ensure_catalog_loaded(force=True)
        return rec

    def run_optional_install(self, dry_run=False):
        """Install enabled optional catalog packages via setup.yml --tags optional."""
        rec = self.run_ansible_playbook(
            "setup.yml",
            tags=["optional"],
            dry_run=dry_run,
            return_label="Optional Catalog",
        )
        self.ensure_catalog_loaded(force=True)
        return rec

    def run_custom_playbook_prompt(self):
        """Prompt user to choose a playbook, tags, pull, and dry-run (`bushel run` parity)."""
        self._suspend_curses()
        print("\n" + "=" * 75)
        print("▶️  MANUAL PLAYBOOK EXECUTION (bushel run / apply)")
        print("=" * 75)
        print("Available Playbooks: site (default), setup, cleanup, update, schedule")
        pb = input("Playbook [site]: ").strip() or "site.yml"
        if not pb.endswith(".yml"):
            pb = f"{pb}.yml"
        tags_raw = input("Comma-separated Ansible tags (blank for all): ").strip()
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else None
        pull_ans = input("Sync release channel from GitHub first (--pull)? [y/N]: ").strip().lower()
        dry_ans = input("Dry-run preview mode (--dry-run)? [y/N]: ").strip().lower()
        self.run_ansible_playbook(
            playbook_name=pb,
            tags=tags,
            dry_run=(dry_ans in ("y", "yes")),
            pull_first=(pull_ans in ("y", "yes")),
            return_label="TUI",
        )
        self.refresh_logs_data()

    def view_full_log_interactive(self):
        """Display the full log content for the currently selected run in terminal."""
        self._suspend_curses()
        run_id = None
        if self.run_history and 0 <= self.logs_cursor < len(self.run_history):
            run_id = self.run_history[self.logs_cursor].get("run_id")
        log_data = get_log_content(run_id=run_id, tail_lines=200)
        print("\n" + "=" * 80)
        print(f"📄 LOG OUTPUT — Run ID: {run_id or 'Latest'} ({log_data.get('log_file') or 'N/A'})")
        print("=" * 80)
        print(log_data.get("content", "No log output available."))
        print("=" * 80)
        input("\nPress [Enter] to return to Logs screen...")
        self._resume_curses()

    def prompt_optional_filter(self):
        """Prompt user for a search/filter string on the Optional Catalog screen."""
        self._suspend_curses()
        print("\n" + "=" * 70)
        print("🔍 FILTER OPTIONAL SOFTWARE CATALOG")
        print("=" * 70)
        q = input(f"Enter search keyword (current: '{self.optional_filter}', blank to clear): ").strip()
        self.optional_filter = q
        self.optional_cursor = 0
        self.optional_scroll = 0
        self._resume_curses()

    def prompt_brew_interval(self):
        """Prompt user to update Homebrew auto-update interval in seconds."""
        self._suspend_curses()
        print("\n" + "=" * 70)
        print("🍺 HOMEBREW AUTO-UPDATE INTERVAL")
        print("=" * 70)
        raw = input(f"Enter interval in seconds (min 3600, current {self.brew_settings['interval_seconds']}): ").strip()
        try:
            val = int(raw)
            self.brew_settings = update_brew_autoupdate_settings(interval_seconds=val)
            self.status_msg = f"Updated Brew auto-update interval to {self.brew_settings['interval_seconds']}s."
        except ValueError:
            self.status_msg = "Cancelled or invalid interval number."
        self._resume_curses()

    def run_channel_sync_interactive(self, rerun_playbook=False, dry_run=False):
        """Execute channel sync and show steps in terminal."""
        self._suspend_curses()
        print("\n" + "=" * 75)
        mode = "DRY-RUN CHANNEL SYNC" if dry_run else "SYNCING RELEASE CHANNEL FROM GITHUB"
        print(f"📡 {mode} (Rerun setup: {'YES' if rerun_playbook else 'NO'})")
        print("=" * 75 + "\n")
        res = sync_channel(rerun_playbook=rerun_playbook, dry_run=dry_run)
        print(f"🔄 Channel Sync [{res['channel']}] -> Tag: {res['target_tag']}")
        for step in res.get("steps", []):
            print(f"  • {step}")
        print("\n" + "=" * 75)
        input("Press [Enter] to return to Channels & Automation...")
        self.ensure_channel_loaded(force=True)
        self._resume_curses()

    def launch_gui_from_tui(self):
        """Launch the local Web/Desktop GUI server (`bushel gui` parity)."""
        self._suspend_curses()
        try:
            from gui.server import start_gui_server

            start_gui_server(host="127.0.0.1", port=8765, open_browser=True)
        except KeyboardInterrupt:
            pass
        except Exception as e:
            print(f"❌ Error launching GUI: {e}")
            input("\nPress [Enter] to return to TUI...")
        self._resume_curses()

    def run_outdated_scan(self):
        """Execute quick scan for outdated packages."""
        self._suspend_curses()
        check_outdated_software()
        input("Press [Enter] to return to Upgrades dashboard...")
        self._resume_curses()

    def generate_and_open_report(self):
        """Generate HTML disk and large file report and open in browser."""
        self._suspend_curses()
        print("\n" + "=" * 75)
        print("📊 GENERATING DISK USAGE & LARGE FILE HTML REPORT")
        print("=" * 75 + "\n")

        try:
            res = actions.generate_report(open_browser=True)
            if res["ok"]:
                print(f"\n🌐 Opened {res['path']} in your default browser!")
            else:
                print(res["output"])
                print(f"❌ Report generation failed (exit {res['exit_code']}).")
        except Exception as e:
            print(f"❌ Error generating report: {e}")

        input("\nPress [Enter] to return to dashboard...")
        self._resume_curses()

    def manage_schedule_menu(self):
        """Interactive schedule configuration, GitHub auto-pull/rerun toggles, and reload submenu."""
        self._suspend_curses()
        while True:
            cur_h, cur_m, clean_on, upd_on = get_current_schedule()
            ch_settings = get_channel_settings()
            auto_pull_on = ch_settings.get("auto_pull", True)
            rerun_on = ch_settings.get("rerun_playbook", True)
            loaded = is_launchagent_loaded()
            status_text = "🟢 Active (Loaded in launchd)" if loaded else "🔴 Disabled / Not Loaded"

            ap_status = "[ON]  (Syncs active release channel tag from GitHub)" if auto_pull_on else "[OFF]"
            rr_status = "[ON]  (Reruns setup playbook after GitHub pull)" if rerun_on else "[OFF]"
            clean_status = "[ON]  (Runs disk reclamation & report)" if clean_on else "[OFF]"
            upd_status = "[ON]  (Runs brew, mas, apps & dev tools)" if upd_on else "[OFF]"

            print("\n" + "=" * 75)
            print("⏰ macOS DAILY MAINTENANCE & GITHUB AUTO-PULL SCHEDULER")
            print("=" * 75)
            print(f"Current Daily Time : {format_schedule_time(cur_h, cur_m)}")
            print(f"GitHub Auto-Pull   : {ap_status}")
            print(f"Auto-Rerun Setup   : {rr_status}")
            print(f"Disk Cleanup Task  : {clean_status}")
            print(f"Software Updates   : {upd_status}")
            print(f"Daemon Status      : {status_text}")
            print(f"LaunchAgent Plist  : {PLIST_PATH}")
            print("=" * 75)
            print("Options:")
            print("  [1] Change Daily Time & Reload Daemon")
            print(f"  [2] Toggle Daily Disk Cleanup (Currently {'ENABLED' if clean_on else 'DISABLED'})")
            print(f"  [3] Toggle Daily Software Updates (Currently {'ENABLED' if upd_on else 'DISABLED'})")
            print("  [4] Reload / Restart Daemon with Current Settings")
            print("  [5] Disable / Unload Daemon")
            print("  [6] View Daemon Logs (tail -n 25)")
            print(f"  [7] Toggle Scheduled GitHub Auto-Pull (Currently {'ENABLED' if auto_pull_on else 'DISABLED'})")
            print(f"  [8] Toggle Scheduled Auto-Rerun Setup (Currently {'ENABLED' if rerun_on else 'DISABLED'})")
            print("  [B] Back")
            print("=" * 75)

            choice = input("Enter option [1-8, B]: ").strip().lower()

            if choice == "1":
                time_str = input("\nEnter new daily time (e.g., '09:00', '14:30', '8:30 PM', '9am'): ").strip()
                parsed = parse_time_input(time_str)
                if not parsed:
                    print(f"❌ Invalid time format '{time_str}'. Please use HH:MM (e.g. 08:30 or 2:30 PM).")
                    input("\nPress [Enter] to continue...")
                    continue

                new_h, new_m = parsed
                update_schedule_in_vars(hour=new_h, minute=new_m)
                print(f"\n⚙️ Updating schedule to {format_schedule_time(new_h, new_m)} and re-rendering LaunchAgent...")

                execute_playbook(
                    "schedule.yml",
                    extra_vars={"schedule_daily_hour": new_h, "schedule_daily_minute": new_m},
                    stream_output=True,
                    channel=ch_settings.get("channel", "stable"),
                )
                print("\n✅ Schedule successfully updated and reloaded in launchd!")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "2":
                new_clean = not clean_on
                update_schedule_in_vars(cleanup_enabled=new_clean)
                print(f"\n⚙️ Daily Disk Cleanup set to: {'ENABLED' if new_clean else 'DISABLED'}")
                input("\nPress [Enter] to continue...")

            elif choice == "3":
                new_upd = not upd_on
                update_schedule_in_vars(updates_enabled=new_upd)
                print(f"\n⚙️ Daily Software Updates set to: {'ENABLED' if new_upd else 'DISABLED'}")
                input("\nPress [Enter] to continue...")

            elif choice == "4":
                print("\n⚙️ Reloading LaunchAgent daemon...")
                execute_playbook(
                    "schedule.yml",
                    extra_vars={"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m},
                    stream_output=True,
                    channel=ch_settings.get("channel", "stable"),
                )
                print("\n✅ LaunchAgent successfully reloaded!")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "5":
                if unload_schedule():
                    print("\n🛑 LaunchAgent daemon unloaded and disabled.")
                else:
                    print("\n⚠️ No LaunchAgent plist found to unload.")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "6":
                log = get_daemon_log(lines=25)
                if log["exists"]:
                    print(f"\n📜 Recent logs from {log['log_file']}:")
                    print("-" * 75)
                    print(log["content"], end="" if log["content"].endswith("\n") else "\n")
                    print("-" * 75)
                else:
                    print(f"\nℹ️ No logs found yet at {log['log_file']}.")
                input("\nPress [Enter] to continue...")

            elif choice == "7":
                new_ap = not auto_pull_on
                update_channel_settings(auto_pull=new_ap)
                print(f"\n⚙️ Scheduled GitHub Auto-Pull set to: {'ENABLED' if new_ap else 'DISABLED'}")
                input("\nPress [Enter] to continue...")

            elif choice == "8":
                new_rr = not rerun_on
                update_channel_settings(rerun_playbook=new_rr)
                print(f"\n⚙️ Scheduled Auto-Rerun Setup set to: {'ENABLED' if new_rr else 'DISABLED'}")
                input("\nPress [Enter] to continue...")

            elif choice in ["b", "q", ""]:
                break

        self._resume_curses()

    # ==========================================================================
    # Main Event Loop & Key Routing
    # ==========================================================================
    def main_loop(self):
        while True:
            if self.current_screen == self.SCREEN_MAIN:
                self.draw_main_menu()
            elif self.current_screen == self.SCREEN_STORAGE:
                self.draw_storage_screen()
            elif self.current_screen == self.SCREEN_UPGRADES:
                self.draw_upgrade_screen()
            elif self.current_screen == self.SCREEN_BLUEPRINT:
                self.draw_blueprint_screen()
            elif self.current_screen == self.SCREEN_OPTIONAL:
                self.draw_optional_screen()
            elif self.current_screen == self.SCREEN_CHANNELS:
                self.draw_channels_screen()
            elif self.current_screen == self.SCREEN_LOGS:
                self.draw_logs_screen()
            elif self.current_screen == self.SCREEN_OVERVIEW:
                self.draw_overview_screen()
            elif self.current_screen == self.SCREEN_BACKUP:
                self.draw_backup_screen()

            key = self.stdscr.getch()

            if key == curses.KEY_RESIZE:
                self.stdscr.clear()
                continue

            if self.current_screen == self.SCREEN_MAIN:
                self.handle_main_menu_key(key)
            elif self.current_screen == self.SCREEN_STORAGE:
                self.handle_storage_key(key)
            elif self.current_screen == self.SCREEN_UPGRADES:
                self.handle_upgrade_key(key)
            elif self.current_screen == self.SCREEN_BLUEPRINT:
                self.handle_blueprint_key(key)
            elif self.current_screen == self.SCREEN_OPTIONAL:
                self.handle_optional_key(key)
            elif self.current_screen == self.SCREEN_CHANNELS:
                self.handle_channels_key(key)
            elif self.current_screen == self.SCREEN_LOGS:
                self.handle_logs_key(key)
            elif self.current_screen == self.SCREEN_OVERVIEW:
                self.handle_overview_key(key)
            elif self.current_screen == self.SCREEN_BACKUP:
                self.handle_backup_key(key)

    def _open_screen(self, screen_name):
        self.current_screen = screen_name
        if screen_name == self.SCREEN_UPGRADES:
            self.status_msg = "Upgrades: [Space] Toggle, [U] Upgrade, [D] Dry-Run, [S] Scan Outdated, [B] Back."
        elif screen_name == self.SCREEN_STORAGE:
            self.status_msg = "Storage: [Space] Toggle, [C] Clean Selected, [D] Dry-Run, [Z] Rescan, [R] Report, [B] Back."
        elif screen_name == self.SCREEN_BLUEPRINT:
            self.ensure_catalog_loaded()
            self.status_msg = "Blueprint: [Space] Toggle, [P/Enter] Provision, [D] Dry-Run, [1-7] Role Presets, [B] Back."
        elif screen_name == self.SCREEN_OPTIONAL:
            self.ensure_catalog_loaded()
            self.status_msg = "Optional Catalog: [Space] Enable/Disable, [I/Enter] Install Enabled, [D] Dry-Run, [/] Filter, [B] Back."
        elif screen_name == self.SCREEN_CHANNELS:
            self.ensure_channel_loaded()
            self.status_msg = "Channels & Brew: [1-3] Set Channel, [Y] Sync, [W] Toggle Brew Auto-Update, [T] Schedule Time, [B] Back."
        elif screen_name == self.SCREEN_OVERVIEW:
            self.ensure_overview_loaded(force=True)
            self.status_msg = "Overview: [R] Refresh, [M] Run Playbook, [Y] Sync Channel, [1-7] Open Module, [B] Back."
        elif screen_name == self.SCREEN_BACKUP:
            self.ensure_backup_loaded(force=True)
            self.status_msg = "Backup: [N] Back Up Now, [D] Dry-Run, [A] Audit, [V] Verify, [Space] Toggle Category, [O] Restore, [B] Back."
        elif screen_name == self.SCREEN_LOGS:
            self.refresh_logs_data()
            self.status_msg = "Logs & Run: [↑/↓] Select Run, [Enter/V] Full Log, [M] Run site.yml, [D] Dry-Run, [P] Pull & Run, [B] Back."
        else:
            self.status_msg = "Use [↑/↓] or [1-7] to select, [0] Overview, [Enter] to open module, [M] Run Playbook, [Q] Quit."

    def handle_main_menu_key(self, key):
        max_idx = len(self.MAIN_MENU_ITEMS) - 1
        if key in [curses.KEY_UP, ord("k")]:
            self.menu_cursor = max(0, self.menu_cursor - 1)
        elif key in [curses.KEY_DOWN, ord("j")]:
            self.menu_cursor = min(max_idx, self.menu_cursor + 1)
        elif key in [ord("0"), ord("o"), ord("O")]:
            self._open_screen(self.SCREEN_OVERVIEW)
        elif key == ord("1"):
            self._open_screen(self.SCREEN_UPGRADES)
        elif key == ord("2"):
            self._open_screen(self.SCREEN_STORAGE)
        elif key == ord("3"):
            self._open_screen(self.SCREEN_BLUEPRINT)
        elif key == ord("4"):
            self._open_screen(self.SCREEN_OPTIONAL)
        elif key in [ord("5"), ord("c"), ord("C")]:
            self._open_screen(self.SCREEN_CHANNELS)
        elif key in [ord("6"), ord("l"), ord("L")]:
            self._open_screen(self.SCREEN_LOGS)
        elif key == ord("7"):
            self._open_screen(self.SCREEN_BACKUP)
        elif key in [10, 13]:  # Enter
            target_screen = self.MAIN_MENU_ITEMS[self.menu_cursor]["screen"]
            self._open_screen(target_screen)
        elif key in [ord("m"), ord("M")]:
            self.run_custom_playbook_prompt()
        elif key in [ord("s"), ord("S")]:
            self.manage_schedule_menu()
        elif key in [ord("r"), ord("R")]:
            self.generate_and_open_report()
        elif key in [ord("g"), ord("G")]:
            self.launch_gui_from_tui()
        elif key in [ord("q"), ord("Q"), 27]:
            sys.exit(0)

    def handle_storage_key(self, key):
        if key in [curses.KEY_UP, ord("k")]:
            self.storage_cursor = max(0, self.storage_cursor - 1)
        elif key in [curses.KEY_DOWN, ord("j")]:
            self.storage_cursor = min(len(self.storage_categories) - 1, self.storage_cursor + 1)
        elif key == ord(" "):
            self.storage_categories[self.storage_cursor]["selected"] = not self.storage_categories[
                self.storage_cursor
            ]["selected"]
        elif key in [ord("a"), ord("A")]:
            any_selected = any(c["selected"] for c in self.storage_categories)
            for c in self.storage_categories:
                c["selected"] = not any_selected
        elif key in [ord("c"), ord("C"), 10, 13]:
            selected_tags = [c["tag"] for c in self.storage_categories if c["selected"]]
            if selected_tags:
                selected_tags.append("report")
                self.run_ansible_cleanup(selected_tags, dry_run=False)
                self.status_msg = "Storage cleanup completed successfully!"
            else:
                self.status_msg = "No categories selected. Use [Space] to select items."
        elif key in [ord("d"), ord("D")]:
            selected_tags = [c["tag"] for c in self.storage_categories if c["selected"]]
            if selected_tags:
                selected_tags.append("report")
                self.run_ansible_cleanup(selected_tags, dry_run=True)
                self.status_msg = "Dry-run preview completed."
            else:
                self.status_msg = "No categories selected for dry run."
        elif key in [ord("r"), ord("R")]:
            self.generate_and_open_report()
        elif key in [ord("z"), ord("Z")]:
            selected = {c["tag"] for c in self.storage_categories if c["selected"]}
            self.disk_stats = get_disk_summary()
            self.storage_categories = get_category_sizes()
            for c in self.storage_categories:
                c["selected"] = c["tag"] in selected
            self.status_msg = "Rescanned disk usage and category sizes."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    def handle_upgrade_key(self, key):
        if key in [curses.KEY_UP, ord("k")]:
            self.upgrade_cursor = max(0, self.upgrade_cursor - 1)
        elif key in [curses.KEY_DOWN, ord("j")]:
            self.upgrade_cursor = min(len(self.upgrade_targets) - 1, self.upgrade_cursor + 1)
        elif key == ord(" "):
            self.upgrade_targets[self.upgrade_cursor]["selected"] = not self.upgrade_targets[self.upgrade_cursor][
                "selected"
            ]
        elif key in [ord("a"), ord("A")]:
            any_selected = any(t["selected"] for t in self.upgrade_targets)
            for t in self.upgrade_targets:
                t["selected"] = not any_selected
        elif key in [ord("u"), ord("U"), 10, 13]:
            selected = [t for t in self.upgrade_targets if t["selected"]]
            if selected:
                self.run_ansible_updates(selected, dry_run=False)
                self.status_msg = "Software upgrades completed!"
            else:
                self.status_msg = "No upgrade targets selected. Use [Space] to select items."
        elif key in [ord("d"), ord("D")]:
            selected = [t for t in self.upgrade_targets if t["selected"]]
            if selected:
                self.run_ansible_updates(selected, dry_run=True)
                self.status_msg = "Dry-run software upgrade preview completed!"
            else:
                self.status_msg = "No upgrade targets selected for dry-run."
        elif key in [ord("s"), ord("S"), ord("o"), ord("O")]:
            self.run_outdated_scan()
            self.status_msg = "Scan for outdated software completed."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    def handle_blueprint_key(self, key):
        cat = self.ensure_catalog_loaded()
        core_items = cat.get("core", [])
        if not core_items:
            if key in [ord("b"), ord("B"), 27]:
                self._open_screen(self.SCREEN_MAIN)
            return

        if key in [curses.KEY_UP, ord("k")]:
            self.blueprint_cursor = max(0, self.blueprint_cursor - 1)
        elif key in [curses.KEY_DOWN, ord("j")]:
            self.blueprint_cursor = min(len(core_items) - 1, self.blueprint_cursor + 1)
        elif key == ord(" "):
            item_id = core_items[self.blueprint_cursor]["id"]
            self.blueprint_selections[item_id] = not self.blueprint_selections.get(item_id, True)
        elif key in [ord("a"), ord("A")]:
            any_sel = any(self.blueprint_selections.get(it["id"], True) for it in core_items)
            for it in core_items:
                self.blueprint_selections[it["id"]] = not any_sel
        elif key in [ord("p"), ord("P"), 10, 13, ord("d"), ord("D")]:
            dry_run = key in [ord("d"), ord("D")]
            dedup_tags = actions.resolve_blueprint_tags(
                [it["id"] for it in core_items if self.blueprint_selections.get(it["id"], True)],
                items=core_items,
            )
            if dedup_tags:
                self.run_ansible_setup(tags=dedup_tags, dry_run=dry_run)
                self.status_msg = "Blueprint setup dry-run completed." if dry_run else "Blueprint setup completed."
            else:
                self.status_msg = "No blueprint items selected. Use [Space] to select items."
        elif key in [ord("f"), ord("F")]:
            self.run_ansible_setup(tags=None, dry_run=False)
            self.status_msg = "Full blueprint setup (setup.yml) completed."
        elif key == ord("1"):
            self.run_ansible_setup(tags=["core"], dry_run=False)
            self.status_msg = "Core blueprint role (--core) completed."
        elif key == ord("2"):
            self.run_ansible_setup(tags=["shell", "fonts"], dry_run=False)
            self.status_msg = "Shell & Nerd Fonts role (--shell) completed."
        elif key == ord("3"):
            self.run_ansible_setup(tags=["languages"], dry_run=False)
            self.status_msg = "Programming languages role (--languages) completed."
        elif key == ord("4"):
            self.run_ansible_setup(tags=["vscode"], dry_run=False)
            self.status_msg = "VS Code & extensions role (--vscode) completed."
        elif key == ord("5"):
            self.run_ansible_setup(tags=["podman"], dry_run=False)
            self.status_msg = "Podman container engine role (--podman) completed."
        elif key == ord("6"):
            self.run_ansible_setup(tags=["optional"], dry_run=False)
            self.status_msg = "Optional catalog role (--optional) completed."
        elif key in [ord("r"), ord("R")]:
            self.ensure_catalog_loaded(force=True)
            self.status_msg = "Refreshed Core Blueprint installation status."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    def handle_optional_key(self, key):
        filtered_items = self.get_filtered_optional_items()
        if key in [curses.KEY_UP, ord("k")]:
            self.optional_cursor = max(0, self.optional_cursor - 1)
        elif key in [curses.KEY_DOWN, ord("j")]:
            if filtered_items:
                self.optional_cursor = min(len(filtered_items) - 1, self.optional_cursor + 1)
        elif key == ord(" "):
            if filtered_items and 0 <= self.optional_cursor < len(filtered_items):
                target = filtered_items[self.optional_cursor]
                new_state = not target.get("enabled", False)
                set_optional_package_enabled(target["id"], enabled=new_state)
                self.ensure_catalog_loaded(force=True)
                self.status_msg = f"Optional package '{target['id']}' {'enabled' if new_state else 'disabled'}."
        elif key in [ord("a"), ord("A")]:
            if filtered_items:
                any_enabled = any(it.get("enabled") for it in filtered_items)
                cat = self.ensure_catalog_loaded()
                all_opt = cat.get("optional", [])
                filtered_ids = {it["id"] for it in filtered_items}
                new_enabled_ids = []
                for it in all_opt:
                    if it["id"] in filtered_ids:
                        if not any_enabled:
                            new_enabled_ids.append(it["id"])
                    elif it.get("enabled"):
                        new_enabled_ids.append(it["id"])
                set_enabled_optional_ids(new_enabled_ids)
                self.ensure_catalog_loaded(force=True)
                self.status_msg = (
                    "Disabled visible optional packages."
                    if any_enabled
                    else "Enabled all visible optional packages."
                )
        elif key in [ord("i"), ord("I"), 10, 13]:
            self.run_optional_install(dry_run=False)
            self.status_msg = "Installed enabled optional catalog packages!"
        elif key in [ord("d"), ord("D")]:
            self.run_optional_install(dry_run=True)
            self.status_msg = "Dry-run install of optional packages completed."
        elif key in [ord("/"), ord("f"), ord("F")]:
            self.prompt_optional_filter()
        elif key in [ord("x"), ord("X")]:
            self.optional_filter = ""
            self.optional_cursor = 0
            self.optional_scroll = 0
            self.status_msg = "Cleared optional catalog filter."
        elif key in [ord("r"), ord("R")]:
            self.ensure_catalog_loaded(force=True)
            self.status_msg = "Refreshed optional catalog installation status."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    def handle_channels_key(self, key):
        ch = self.ensure_channel_loaded()
        if key == ord("1"):
            update_channel_settings(channel="stable")
            self.ensure_channel_loaded(force=True)
            self.status_msg = "Switched active release channel to 'stable'."
        elif key == ord("2"):
            update_channel_settings(channel="test")
            self.ensure_channel_loaded(force=True)
            self.status_msg = "Switched active release channel to 'test'."
        elif key == ord("3"):
            update_channel_settings(channel="edge")
            self.ensure_channel_loaded(force=True)
            self.status_msg = "Switched active release channel to 'edge'."
        elif key in [ord("c"), ord("C")]:
            curr = ch.get("active_channel", "stable")
            idx = VALID_CHANNELS.index(curr) if curr in VALID_CHANNELS else 0
            next_ch = VALID_CHANNELS[(idx + 1) % len(VALID_CHANNELS)]
            update_channel_settings(channel=next_ch)
            self.ensure_channel_loaded(force=True)
            self.status_msg = f"Switched active release channel to '{next_ch}'."
        elif key in [ord("y"), ord("Y")]:
            self.run_channel_sync_interactive(rerun_playbook=False, dry_run=False)
            self.status_msg = "Channel sync completed."
        elif key in [ord("p"), ord("P")]:
            self.run_channel_sync_interactive(rerun_playbook=True, dry_run=False)
            self.status_msg = "Channel sync & setup playbook rerun completed."
        elif key in [ord("d"), ord("D")]:
            self.run_channel_sync_interactive(rerun_playbook=False, dry_run=True)
            self.status_msg = "Dry-run channel sync completed."
        elif key in [ord("w"), ord("W")]:
            new_en = not self.brew_settings.get("enabled", True)
            self.brew_settings = update_brew_autoupdate_settings(enabled=new_en)
            self.status_msg = f"Homebrew Auto-Update {'ENABLED' if new_en else 'DISABLED'}."
        elif key in [ord("g"), ord("G")]:
            new_gr = not self.brew_settings.get("greedy_casks", True)
            self.brew_settings = update_brew_autoupdate_settings(greedy_casks=new_gr)
            self.status_msg = f"Homebrew Greedy Casks {'ENABLED' if new_gr else 'DISABLED'}."
        elif key in [ord("u"), ord("U")]:
            new_pr = not self.brew_settings.get("cleanup_prune_all", True)
            self.brew_settings = update_brew_autoupdate_settings(cleanup_prune_all=new_pr)
            self.status_msg = f"Homebrew Prune Old Caches {'ENABLED' if new_pr else 'DISABLED'}."
        elif key in [ord("i"), ord("I")]:
            self.prompt_brew_interval()
        elif key in [ord("n"), ord("N")]:
            self.brew_settings = update_brew_autoupdate_settings(
                enabled=self.brew_settings.get("enabled", True),
                configure_native_tap=True,
            )
            self.status_msg = "Synchronized native homebrew/autoupdate tap daemon."
        elif key in [ord("a"), ord("A")]:
            new_ap = not ch.get("auto_pull", True)
            update_channel_settings(auto_pull=new_ap)
            self.ensure_channel_loaded(force=True)
            self.status_msg = f"Scheduled GitHub Auto-Pull {'ENABLED' if new_ap else 'DISABLED'}."
        elif key in [ord("e"), ord("E")]:
            new_rr = not ch.get("rerun_playbook", True)
            update_channel_settings(rerun_playbook=new_rr)
            self.ensure_channel_loaded(force=True)
            self.status_msg = f"Scheduled Auto-Rerun Setup {'ENABLED' if new_rr else 'DISABLED'}."
        elif key in [ord("k"), ord("K")]:
            _, _, clean_on, _ = get_current_schedule()
            update_schedule_in_vars(cleanup_enabled=not clean_on)
            self.status_msg = f"Daily Scheduled Disk Cleanup {'ENABLED' if not clean_on else 'DISABLED'}."
        elif key in [ord("v"), ord("V")]:
            _, _, _, upd_on = get_current_schedule()
            update_schedule_in_vars(updates_enabled=not upd_on)
            self.status_msg = f"Daily Scheduled Software Updates {'ENABLED' if not upd_on else 'DISABLED'}."
        elif key in [ord("l"), ord("L")]:
            cur_h, cur_m, _, _ = get_current_schedule()
            self.run_ansible_playbook(
                "schedule.yml",
                extra_vars={"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m},
                return_label="Channels & Automation",
            )
            self.status_msg = "Reloaded LaunchAgent schedule daemon."
        elif key in [ord("x"), ord("X")]:
            self.status_msg = "Unloaded LaunchAgent daemon." if unload_schedule() else "No LaunchAgent plist found to unload."
        elif key in [ord("t"), ord("T"), ord("s"), ord("S")]:
            self.manage_schedule_menu()
            self.ensure_channel_loaded(force=True)
        elif key in [ord("r"), ord("R")]:
            self.ensure_channel_loaded(force=True)
            self.status_msg = "Refreshed channel, git, brew, and schedule status."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    def handle_logs_key(self, key):
        if key in [curses.KEY_UP, ord("k")]:
            if self.run_history:
                self.logs_cursor = max(0, self.logs_cursor - 1)
                sel_id = self.run_history[self.logs_cursor].get("run_id")
                self.current_log_data = get_log_content(run_id=sel_id, tail_lines=100)
        elif key in [curses.KEY_DOWN, ord("j")]:
            if self.run_history:
                self.logs_cursor = min(len(self.run_history) - 1, self.logs_cursor + 1)
                sel_id = self.run_history[self.logs_cursor].get("run_id")
                self.current_log_data = get_log_content(run_id=sel_id, tail_lines=100)
        elif key in [10, 13, ord("v"), ord("V")]:
            self.view_full_log_interactive()
        elif key in [ord("m"), ord("M")]:
            self.run_ansible_playbook("site.yml", dry_run=False, pull_first=False, return_label="Logs & Run")
            self.refresh_logs_data()
            self.status_msg = "Executed full playbook (site.yml)."
        elif key in [ord("d"), ord("D")]:
            self.run_ansible_playbook("site.yml", dry_run=True, pull_first=False, return_label="Logs & Run")
            self.refresh_logs_data()
            self.status_msg = "Completed dry-run of full playbook (site.yml)."
        elif key in [ord("p"), ord("P")]:
            self.run_ansible_playbook("site.yml", dry_run=False, pull_first=True, return_label="Logs & Run")
            self.refresh_logs_data()
            self.status_msg = "Synced channel and executed full playbook (site.yml)."
        elif key in [ord("w"), ord("W")]:
            self.run_custom_playbook_prompt()
        elif key in [ord("r"), ord("R")]:
            self.refresh_logs_data()
            self.status_msg = "Refreshed run history and log output."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)

    # ==========================================================================
    # Screen 7: BACKUP & RESTORE (`bushel backup …` / `bushel restore`, GUI Backup tab)
    # ==========================================================================
    def _backup_kpi(self, bk):
        if bk.get("error"):
            return "⚠️ CONFIG ERROR", bk["error"], self._color_pair(5)
        if not bk.get("configured"):
            return "⚪ NOT SET UP", "Press [7] → [U] to run the setup wizard", curses.A_DIM
        if bk.get("setup_complete") is False and not bk.get("running"):
            return "🟡 SETUP INCOMPLETE", f"Next: {bk.get('next_step') or 'finish setup'} · press [7] → [U]", self._color_pair(3)
        if bk.get("running"):
            value, color = "🔄 RUNNING", self._color_pair(3)
        elif bk.get("any_due"):
            value, color = "🟡 DUE", self._color_pair(3)
        else:
            value, color = "✅ UP TO DATE", self._color_pair(2)
        last = (bk.get("oldest_last_success") or "never").replace("T", " ")[:16]
        dests = ", ".join(d["name"] for d in bk.get("destinations", []))
        sub = f"Last OK {last} · {bk.get('schedule', '')}{'' if bk.get('schedule_loaded') else ' (not loaded)'} · {dests}"
        if not bk.get("passphrase_set"):
            sub += " · no passphrase"
        return value, sub, color

    def ensure_backup_loaded(self, force=False):
        if self.backup_data is None or force:
            try:
                cfg = bc.load_config()
                self.backup_data = {"cfg": cfg, "status": bm.get_backup_status(cfg),
                                    "categories": bc.category_rows(cfg), "error": None,
                                    "setup": bsu.setup_checklist(cfg)}
            except bc.ConfigError as e:
                self.backup_data = {"cfg": None, "status": bm.get_backup_status(), "categories": [], "error": str(e),
                                    "setup": None}
        return self.backup_data

    def draw_backup_screen(self):
        self.stdscr.clear()
        height, width = self._get_dimensions()
        data = self.ensure_backup_loaded()
        st = data["status"]
        header = " 💾 Backup & Restore (bushel backup / bushel restore / GUI Backup tab) "
        self._safe_addstr(1, max(2, (width - len(header)) // 2), header, self._color_pair(1) | curses.A_BOLD)
        y = 3
        if data["error"]:
            self._safe_addstr(y, 4, f"⚠️  Config error: {data['error']}  ([C] edit config)", self._color_pair(5) | curses.A_BOLD)
            y += 2
        lr = st.get("last_run") or {}
        self._safe_addstr(y, 4, f"Machine: {st['machine_id']}   Config: {st['config_path']}", curses.A_DIM)
        sch = st["schedule"]
        self._safe_addstr(y + 1, 4, f"Schedule: {sch['description']}  "
                          f"[{'LOADED' if sch['loaded'] else 'NOT LOADED'}]   "
                          f"Secrets passphrase: {'✅ in Keychain' if st['passphrase_set'] else '⚠️  not set'}   "
                          f"Last run: {(lr.get('finished_at') or 'never').replace('T', ' ')[:16]} {lr.get('status', '')}",
                          self._color_pair(2) if sch["loaded"] else self._color_pair(3))
        y += 3
        setup = data.get("setup")
        if setup and not setup.get("complete"):
            marks = "  ".join(f"{'✅' if s_['done'] else '○'} {s_['label']}" for s_ in setup["steps"] if s_["required"])
            self._safe_addstr(y - 1, 4, f"🧭 Setup incomplete (next: {setup['next_step']}) — press [U] for the wizard",
                              self._color_pair(3) | curses.A_BOLD)
            self._safe_addstr(y, 6, marks, curses.A_DIM)
            y += 2
        self._safe_addstr(y, 4, "── Destinations ([+] Add, [X] Remove, [E] Enable/Disable, [F] Profile, [T] Test) ─────────────",
                          self._color_pair(1))
        y += 1
        if not st["destinations"]:
            self._safe_addstr(y, 6, "No destinations yet. Press [+] to add a NAS (smb), folder, iCloud Drive or OneDrive.", curses.A_DIM)
            y += 1
        for d in st["destinations"]:
            if y >= height - 12:
                break
            mark = "●" if d["enabled"] else "○"
            last = (d.get("last_success") or "never").replace("T", " ")[:16]
            row = (f"{mark} {d['name']:<12} {d['type']:<7} {d.get('profile') or '':<10} {str(d.get('status')).upper():<8} "
                   f"{'DUE ' if d['due'] else ''}last OK {last}  {d.get('target') or ''}")
            color = self._color_pair(2) if d.get("status") == "ok" else (
                self._color_pair(5) if d.get("status") in ("failed", "missed") else curses.A_NORMAL)
            self._safe_addstr(y, 6, row, color if d["enabled"] else curses.A_DIM)
            y += 1
        y += 1
        self._safe_addstr(y, 4, "── Categories ([↑/↓] Select, [Space] Toggle; ★ = sent to essentials destinations) ─────────",
                          self._color_pair(1))
        y += 1
        for i, c in enumerate(data["categories"]):
            if y >= height - 6:
                break
            row = f"[{'x' if c['enabled'] else ' '}] {c['id']:<14}{'★' if c['essential'] else ' '} {c['label']}"
            attr = self._color_pair(4) | curses.A_BOLD if i == self.backup_cursor else curses.A_NORMAL
            self._safe_addstr(y, 6, row, attr)
            y += 1
        cfg = data["cfg"]
        if cfg and y < height - 5:
            ws = cfg["workspaces"]
            self._safe_addstr(y + 1, 4, f"Workspaces: {', '.join(ws['roots']) or '(none)'}   .gitignore: "
                              f"{'ON' if ws['respect_gitignore'] else 'OFF'}   ignore file: {ws['ignore_file']}   "
                              f"excludes: {bc.get_excludes_path()}", curses.A_DIM)
        actions_y = height - 4
        self._safe_addstr(actions_y, 4, "── Backup & Restore Actions ─────────────────────────────────────────────────────────────────",
                          self._color_pair(1))
        self._safe_addstr(actions_y + 1, 4, "[U] Setup Wizard  [N] Back Up Now  [D] Dry-Run  [A] Audit  [V] Verify  [K] List Backups  [O] Restore  "
                          "[S] Schedule  [W] Workspaces  [H] Photos  [I] Excludes  [P] Passphrase  [L] Log  [C] Config  [R] Refresh  [B] Back",
                          curses.A_BOLD)
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        self.stdscr.refresh()

    def _backup_session(self, title, fn, pause=True):
        """Leave curses, run fn() (which may prompt/print), report errors, return to the Backup screen."""
        self._suspend_curses()
        print(f"\n{'=' * 75}\n{title}\n{'=' * 75}")
        msg = f"{title}: done."
        try:
            out = fn()
            if isinstance(out, str):
                msg = out
        except (bc.ConfigError, bm.BackupError, RuntimeError, OSError, ValueError) as e:
            print(f"❌ {e}")
            msg = f"{title}: {e}"
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
            msg = f"{title}: cancelled."
        if pause:
            input("\nPress [Enter] to return to Backup & Restore...")
        self._resume_curses()
        self.ensure_backup_loaded(force=True)
        self.overview_status = None
        self.status_msg = msg
        return msg

    @staticmethod
    def _progress(msg):
        print(msg, flush=True)

    @staticmethod
    def _ask(prompt, default=""):
        ans = input(f"{prompt}{f' [{default}]' if default not in ('', None) else ''}: ").strip()
        return ans or default

    @staticmethod
    def _ask_yes(prompt, default=True):
        ans = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not ans else ans.startswith("y")

    def _save_backup_cfg(self, cfg):
        bc.save_config(cfg)

    def backup_run(self, dry_run=False):
        def go():
            cfg = bc.load_config()
            res = bm.run_backup(cfg, dry_run=dry_run, progress=self._progress)
            backup_cli._human_run(res)
            return f"Backup{' dry-run' if dry_run else ''} finished: {'OK' if res.get('success') else 'with problems'}."
        return self._backup_session("💾 Back Up Now" + (" (dry-run)" if dry_run else ""), go)

    def backup_audit(self):
        def go():
            res = bsu.run_audit(bc.load_config(), include_sizes=True, progress=self._progress)
            backup_cli._human_audit(res)
            return "Audit: ready for migration." if res.get("ready") else f"Audit: {len(res.get('warnings', []))} warning(s)."
        return self._backup_session("🔎 Migration Audit", go)

    def backup_verify(self):
        def go():
            cfg = bc.load_config()
            checksum = self._ask_yes("Compare checksums too (slower)?", default=False)
            results = []
            for d in [d for d in cfg["destinations"] if d.get("enabled")]:
                try:
                    results.append(bm.verify_destination(cfg, d, checksum=checksum, progress=self._progress))
                except bm.BackupError as e:
                    results.append({"name": d["name"], "ok": False, "error": str(e)})
            if not results:
                raise bc.ConfigError("No enabled destinations.")
            backup_cli._human_verify(results)
            return "Verify: in sync." if all(r.get("ok") for r in results) else "Verify: differences found."
        return self._backup_session("🧪 Verify Backup", go)

    def backup_list(self):
        def go():
            cfg = bc.load_config()
            for d in [d for d in cfg["destinations"] if d.get("enabled")]:
                try:
                    info = bm.list_backups(d)
                except bm.BackupError as e:
                    print(f"❌ {d['name']}: {e}")
                    continue
                print(f"📁 {d['name']} ({info['base']})")
                for m in info["machines"] or [{"machine_id": "(no backups yet)"}]:
                    print(f"   • {m['machine_id']}  {m.get('created_at') or ''}")
        return self._backup_session("📚 Backups at Destinations", go)

    def backup_test_destinations(self):
        def go():
            cfg = bc.load_config()
            for d in cfg["destinations"]:
                r = bsu.test_destination(d, notify=lambda m: self._progress(f"⏳ {m}"))
                free = f" ({format_bytes(r['free_bytes'])} free)" if r.get("free_bytes") else ""
                print(f"{'✅' if r['ok'] else '❌'} {d['name']}: {r['message']}{free}")
        return self._backup_session("🔌 Test Destinations", go)

    def backup_add_destination(self):
        def go():
            kind = self._ask("Type (smb, folder, icloud, onedrive)", "smb").lower()
            name = self._ask("Name", "nas" if kind == "smb" else kind)
            hint = {"smb": "SMB URL (smb://host/share/Bushel)", "folder": "Folder path",
                    "icloud": "Sub-folder in iCloud Drive", "onedrive": "Sub-folder in OneDrive"}.get(kind, "Target")
            target = self._ask(hint, "Bushel" if kind in ("icloud", "onedrive") else "")
            profile = self._ask("Profile (full / essentials)", "essentials" if kind in ("icloud", "onedrive") else "full")
            keep = self._ask("Keep changed/deleted files for N days", "30")
            cfg = bc.load_config()
            bc.add_destination(cfg, bc.make_destination(name, kind, target or None, profile=profile,
                                                        keep_changed_days=keep))
            self._save_backup_cfg(cfg)
            r = bsu.test_destination(bc.get_destination(cfg, name),
                                     notify=lambda m: self._progress(f"⏳ {m}"))
            print(f"{'✅' if r['ok'] else '⚠️ '} {name}: {r['message']}")
            return f"Added destination {name}."
        return self._backup_session("➕ Add Backup Destination", go)

    def _pick_destination(self, cfg):
        names = [d["name"] for d in cfg["destinations"]]
        if not names:
            raise bc.ConfigError("No destinations configured.")
        for i, n in enumerate(names, 1):
            print(f"  [{i}] {n}")
        ans = self._ask("Destination (number or name)", names[0] if len(names) == 1 else "")
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]
        if ans in names:
            return ans
        raise bc.ConfigError(f"Unknown destination '{ans}'.")

    def backup_dest_action(self, action):
        def go():
            cfg = bc.load_config()
            name = self._pick_destination(cfg)
            if action == "remove":
                if not self._ask_yes(f"Remove '{name}' from the config (backed-up files stay)?", default=False):
                    return "Remove cancelled."
                bc.remove_destination(cfg, name)
            elif action == "toggle":
                bc.update_destination(cfg, name, enabled=not bc.get_destination(cfg, name).get("enabled", True))
            elif action == "profile":
                bc.update_destination(cfg, name, profile=self._ask("Profile (full / essentials)", "full"),
                                      keep_changed_days=self._ask("Keep changed files (days, blank = unchanged)", ""))
            self._save_backup_cfg(cfg)
            return f"Destination {name}: {action} saved."
        return self._backup_session("📁 Destination", go, pause=False)

    def backup_toggle_category(self):
        data = self.ensure_backup_loaded()
        if not data["cfg"] or not data["categories"]:
            self.status_msg = "Fix the config first ([C] edit config)."
            return
        row = data["categories"][self.backup_cursor]
        cfg = bc.load_config()
        bc.set_categories(cfg, [row["id"]], not row["enabled"])
        self._save_backup_cfg(cfg)
        self.ensure_backup_loaded(force=True)
        self.overview_status = None
        self.status_msg = f"Category {row['id']} {'disabled' if row['enabled'] else 'enabled'}."

    def backup_schedule_menu(self):
        def go():
            cfg = bc.load_config()
            sch = cfg["schedule"]
            print(f"Current: {bs.describe(sch)}  (LaunchAgent {'loaded' if bs.is_loaded() else 'not loaded'})")
            freq = self._ask("Frequency (hourly / daily / weekly)", sch["frequency"])
            time_str = self._ask("Time (HH:MM, 2:30pm, 9am)", f"{sch['hour']:02d}:{sch['minute']:02d}")
            weekday = self._ask("Weekday (sun…sat or 0-6)", str(sch["weekday"])) if freq == "weekly" else None
            bc.apply_schedule(cfg, frequency=freq, time=time_str, weekday=weekday,
                              catch_up=self._ask_yes("Catch up missed runs (Mac off/asleep, NAS unreachable)?",
                                                     sch["catch_up"]),
                              require_ac_power=self._ask_yes("Only run scheduled backups on AC power?",
                                                             sch["require_ac_power"]),
                              priority=self._ask("Priority of scheduled runs (auto / normal / low)", sch["priority"]),
                              enabled=self._ask_yes("Enable scheduled backups?", sch["enabled"]))
            self._save_backup_cfg(cfg)
            if self._ask_yes("Install / reload the io.bushel.backup LaunchAgent now?", True):
                res = bs.install(cfg)
                print(f"✅ LaunchAgent {'loaded' if res['loaded'] else 'removed (schedule disabled)'}: {res['description']}")
            return f"Backup schedule: {bs.describe(cfg['schedule'])}."
        return self._backup_session("⏰ Backup Schedule", go)

    def backup_workspaces_menu(self):
        def go():
            cfg = bc.load_config()
            ws = cfg["workspaces"]
            roots = self._ask("Workspace roots (comma-separated)", ", ".join(ws["roots"]))
            print(bc.GITIGNORE_HELP)
            bc.apply_workspaces(cfg, roots=[r.strip() for r in roots.split(",")],
                                respect_gitignore=self._ask_yes("Respect each repo's .gitignore?", ws["respect_gitignore"]),
                                ignore_file=self._ask("Per-folder ignore file name", ws["ignore_file"]))
            self._save_backup_cfg(cfg)
            return "Workspace settings saved."
        return self._backup_session("💻 Smart Workspace Backup", go)

    def backup_photos_menu(self):
        def go():
            cfg = bc.load_config()
            print(bc.PHOTOS_HELP)
            mode = self._ask("Photos library (include / skip)", cfg["paths"]["photos_library"])
            bc.apply_photos(cfg, mode)
            self._save_backup_cfg(cfg)
            return f"Photos library: {mode}."
        return self._backup_session("🖼  Photos Library", go)

    def _edit_file(self, path):
        import shlex
        import subprocess

        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        subprocess.call(shlex.split(editor) + [path])

    def backup_edit_excludes(self):
        def go():
            path = bc.ensure_excludes_file()
            print(f"Dependency excludes: {path}  ({len(bc.read_excludes())} patterns)")
            if self._ask_yes("Reset to the built-in defaults instead of editing?", default=False):
                os.remove(bc.get_excludes_path())
                bc.ensure_excludes_file()
                return "Excludes reset to defaults."
            self._edit_file(bc.get_excludes_path())
            return f"Excludes saved ({len(bc.read_excludes())} patterns)."
        return self._backup_session("🚫 Dependency Excludes", go, pause=False)

    def backup_edit_config(self):
        try:
            bc.load_config()  # creates the file with defaults when missing
        except bc.ConfigError:
            pass
        self._suspend_curses()
        self._edit_file(bc.get_config_path())
        self._resume_curses()
        self.ensure_backup_loaded(force=True)
        self.status_msg = "Config error: " + self.backup_data["error"] if self.backup_data["error"] else "Config saved."

    def backup_set_passphrase(self):
        import getpass

        def go():
            cfg = bc.load_config()
            print("The passphrase encrypts the secrets bundle and is stored in your login Keychain.")
            print("⚠️  Also save it in a password manager: the new Mac needs it to restore secrets.")
            p1 = getpass.getpass("New passphrase: ")
            if p1 != getpass.getpass("Repeat: "):
                raise bc.ConfigError("Passphrases don't match.")
            bm.set_passphrase(cfg["secrets"]["keychain_service"], p1)
            return "Secrets passphrase saved to the Keychain."
        return self._backup_session("🔐 Secrets Passphrase", go)

    def backup_setup_wizard(self):
        """Same prompts as `bushel backup setup` (backup_setup.run_interactive)."""
        import getpass

        tui = self

        class _IO:
            say = staticmethod(tui._progress)
            ask = staticmethod(tui._ask)
            yes = staticmethod(tui._ask_yes)

            @staticmethod
            def secret(prompt):
                return getpass.getpass(f"{prompt}: ")

        def go():
            out = bsu.run_interactive(_IO())
            if out.get("cancelled"):
                return "Setup wizard: nothing saved."
            done = bsu.setup_checklist()
            return "Backup setup complete." if done["complete"] else f"Setup saved. Next: {done['next_step']}."
        return self._backup_session("🧭 Backup Setup Wizard", go)

    def backup_show_log(self):
        def go():
            log = bs.read_log(lines=40)
            print(log["content"] or f"No backup log yet at {log['log_file']}")
        return self._backup_session("📄 Backup Log", go)

    def backup_restore(self):
        import getpass
        import restore_manager as rm

        def go():
            cfg = bc.load_config()
            source = rm.resolve_source(cfg, self._ask("Restore from (destination name, smb:// URL or folder; blank = auto)", "") or None)
            machine = self._ask("Machine ID (blank = auto)", "") or None
            cats = self._ask(f"Categories (comma-separated, blank = all: {', '.join(bc.CATEGORY_IDS)})", "")
            cats = [c.strip() for c in cats.split(",") if c.strip()] or None
            dry = self._ask_yes("Dry-run (show the plan only)?", True)
            install = self._ask_yes("Reinstall software from the inventory (brew bundle, VS Code, pipx, uv, npm)?", True)
            passphrase = bm.get_passphrase(cfg["secrets"]["keychain_service"])
            if not dry and not passphrase:
                passphrase = getpass.getpass("Secrets passphrase (blank = skip secrets): ") or None
            overwrite = (not dry) and self._ask_yes("Overwrite without keeping *.bushel-pre-restore copies?", False)
            res = rm.restore(cfg, source, machine_id=machine, categories=cats, dry_run=dry, passphrase=passphrase,
                             skip_secrets=not passphrase, install_software=install, overwrite=overwrite,
                             progress=self._progress)
            rm.print_human(res)
            return f"Restore{' plan' if dry else ''} finished: {'OK' if res.get('success') else 'with problems'}."
        return self._backup_session("♻️  Restore onto this Mac", go)

    def handle_backup_key(self, key):
        n = len((self.backup_data or {}).get("categories") or [])
        handlers = {
            "u": self.backup_setup_wizard,
            "n": lambda: self.backup_run(False),
            "d": lambda: self.backup_run(True),
            "a": self.backup_audit,
            "v": self.backup_verify,
            "k": self.backup_list,
            "t": self.backup_test_destinations,
            "+": self.backup_add_destination,
            "=": self.backup_add_destination,
            "x": lambda: self.backup_dest_action("remove"),
            "e": lambda: self.backup_dest_action("toggle"),
            "f": lambda: self.backup_dest_action("profile"),
            "s": self.backup_schedule_menu,
            "w": self.backup_workspaces_menu,
            "h": self.backup_photos_menu,
            "i": self.backup_edit_excludes,
            "c": self.backup_edit_config,
            "p": self.backup_set_passphrase,
            "l": self.backup_show_log,
            "o": self.backup_restore,
            " ": self.backup_toggle_category,
        }
        if key in [curses.KEY_UP]:
            self.backup_cursor = max(0, self.backup_cursor - 1)
        elif key in [curses.KEY_DOWN]:
            self.backup_cursor = min(max(0, n - 1), self.backup_cursor + 1)
        elif key in [ord("r"), ord("R")]:
            self.ensure_backup_loaded(force=True)
            self.status_msg = "Refreshed backup status."
        elif key in [ord("b"), ord("B"), 27]:
            self._open_screen(self.SCREEN_MAIN)
        elif key in [ord("q"), ord("Q")]:
            sys.exit(0)
        elif 0 <= key < 256 and chr(key).lower() in handlers:
            handlers[chr(key).lower()]()

    @staticmethod
    def check_outdated_software(*args, **kwargs):
        return check_outdated_software()


# Backward compatibility alias
MacCleanupTUI = MacSuiteTUI


def main():
    try:
        curses.wrapper(lambda stdscr: MacSuiteTUI(stdscr).main_loop())
    except KeyboardInterrupt:
        pass
    print("\n👋 macOS Management Suite exited.\n")


if __name__ == "__main__":
    main()
