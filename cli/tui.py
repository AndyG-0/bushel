#!/usr/bin/env python3
"""
Interactive Terminal User Interface (TUI) for macOS Blueprint Setup, Maintenance,
Upgrades, Storage Reclamation, Optional Catalog, Release Channels, Brew Auto-Update & Logs.
Provides 100% feature parity with the Unified CLI (`cli/main.py`) and Web/Desktop GUI (`gui/server.py`).
"""

import os
import sys
import unicodedata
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
import doctor  # noqa: E402

PLAYBOOKS_DIR = os.path.join(WORKSPACE_DIR, "playbooks")
SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")
VARS_FILE = None  # None: the user's settings (see user_settings)


def get_current_schedule():
    """Read current schedule and task toggles (see schedule_manager)."""
    return _sm.get_current_schedule(vars_file=VARS_FILE)


def update_schedule_in_vars(hour=None, minute=None, cleanup_enabled=None, updates_enabled=None):
    """Persist schedule time and task toggles (see schedule_manager)."""
    return _sm.update_schedule_in_vars(hour, minute, cleanup_enabled, updates_enabled, vars_file=VARS_FILE)


def check_outdated_software():
    """Scan and print outdated software across package managers (shared with CLI & GUI)."""
    print("\n🔍 Scanning for outdated software & packages...")
    print(actions.format_outdated_report(actions.scan_outdated()))


def get_default_upgrade_targets():
    """Return default selectable software upgrade categories (shared with CLI & GUI)."""
    return actions.get_upgrade_targets()


def display_width(text):
    """Terminal columns a string takes (emoji and CJK take two)."""
    total = 0
    for ch in text:
        if unicodedata.combining(ch) or ch in "\u200d\ufe0f":
            continue
        total += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return total


def clip(text, width):
    """text cut to a number of terminal columns, with … when something was cut."""
    if display_width(text) <= width:
        return text
    out, used = "", 0
    for ch in text:
        w = display_width(ch)
        if used + w > width - 1:
            break
        out, used = out + ch, used + w
    return out + "…" if width > 0 else ""


def pad(text, width):
    text = clip(text, width)
    return text + " " * (width - display_width(text))


def flow(parts, width, sep="  "):
    """Join parts into as few lines as fit, never splitting a part."""
    lines = []
    for part in parts:
        if lines and display_width(lines[-1]) + len(sep) + display_width(part) <= width:
            lines[-1] += sep + part
        else:
            lines.append(part)
    return lines


# (key, short label for the footer, explanation for the help screen). One table, so neither can go out of date.
NAV = [("B", "Back", "Back to the main menu (also Esc)"), ("Q", "Quit", "Quit Bushel")]
SCREEN_KEYS = {
    "MAIN_MENU": [
        ("0", "Overview", "Everything at a glance"), ("1-7", "Open", "Open a module (or ↑/↓ and Enter)"),
        ("M", "Run Playbook", "Choose and run an Ansible playbook"), ("S", "Scheduler", "Daily automation"),
        ("R", "Report", "Write and open the HTML report"), ("G", "GUI", "Open the web interface"),
        ("Q", "Quit", "Quit Bushel")],
    "OVERVIEW": [
        ("↑/↓", "Scroll", "Scroll"), ("R", "Refresh", "Read everything again"),
        ("M", "Run Playbook", "Choose and run an Ansible playbook"),
        ("Y", "Sync Channel", "Update Bushel to the channel's version"),
        ("1-7", "Open", "Open a module")] + NAV,
    "STORAGE": [
        ("Space", "Select", "Select or deselect the highlighted item"),
        ("C", "Clean", "Delete what is selected (also Enter)"), ("D", "Dry-Run", "Show what would be deleted"),
        ("A", "All/None", "Select everything or nothing"), ("Z", "Rescan", "Measure sizes again"),
        ("R", "Report", "Write and open the HTML report")] + NAV,
    "UPGRADES": [
        ("Space", "Select", "Select or deselect the highlighted item"),
        ("U", "Upgrade", "Upgrade what is selected (also Enter)"), ("D", "Dry-Run", "Show what would be upgraded"),
        ("S", "Scan", "List outdated software"), ("A", "All/None", "Select everything or nothing")] + NAV,
    "BLUEPRINT": [
        ("Space", "Select", "Select or deselect the highlighted item"),
        ("P", "Provision", "Install what is selected (also Enter)"), ("D", "Dry-Run", "Show what would change"),
        ("F", "Full Setup", "Run the whole setup playbook"), ("1", "Core", "Run the core role now"),
        ("2", "Shell", "Run the shell and fonts roles now"), ("3", "Languages", "Run the languages role now"),
        ("4", "VS Code", "Run the VS Code role now"), ("5", "Podman", "Run the Podman role now"),
        ("6", "Optional", "Install enabled optional packages now"), ("A", "All/None", "Select everything or nothing"),
        ("R", "Refresh", "Check what is installed again")] + NAV,
    "OPTIONAL": [
        ("Space", "Enable", "Enable or disable the highlighted package"),
        ("I", "Install", "Install enabled packages (also Enter)"), ("D", "Dry-Run", "Show what would be installed"),
        ("A", "All/None", "Enable all listed packages or none"), ("/", "Filter", "Search"),
        ("X", "Clear Filter", "Show everything"), ("R", "Refresh", "Check what is installed again")] + NAV,
    "CHANNELS": [
        ("1", "Stable", "Follow the stable channel"), ("2", "Test", "Follow the test channel"),
        ("3", "Edge", "Follow the edge channel"), ("C", "Cycle", "Next channel"),
        ("Y", "Sync", "Update Bushel to the channel's version"), ("P", "Sync+Setup", "Update, then run setup"),
        ("D", "Dry-Run", "Show what a sync would do"), ("W", "Brew Auto", "Homebrew auto-update on/off"),
        ("G", "Greedy", "Also upgrade apps that update themselves"), ("U", "Prune", "Delete old Homebrew downloads"),
        ("I", "Interval", "How often Homebrew updates"), ("N", "Native Tap", "Sync the homebrew/autoupdate job"),
        ("T", "Time", "Set the daily time (also S)"), ("A", "Auto-Pull", "Update Bushel daily"),
        ("E", "Rerun", "Run setup after a daily update"), ("K", "Cleanup", "Daily cleanup on/off"),
        ("V", "Updates", "Daily software updates on/off"), ("L", "Load", "Load or reload the daily job"),
        ("X", "Unload", "Stop the daily job"), ("R", "Refresh", "Read everything again")] + NAV,
    "LOGS": [
        ("↑/↓", "Select", "Select a run"), ("V", "Full Log", "Show the whole log (also Enter)"),
        ("M", "Run site.yml", "Run the full playbook"), ("D", "Dry-Run", "Full playbook, changing nothing"),
        ("P", "Pull & Run", "Update Bushel, then run the full playbook"),
        ("W", "Other Playbook", "Choose a playbook to run"), ("R", "Refresh", "Read everything again")] + NAV,
    "BACKUP": [
        ("N", "Back Up Now", "Back up to every enabled destination"),
        ("D", "Dry-Run", "Show what would be copied"),
        ("Y", "Doctor", "Test whether a restore would work"),
        ("V", "Verify", "Compare the backup with this Mac"),
        ("A", "Audit", "What a move to a new Mac would miss"),
        ("O", "Restore", "Restore, or preview a restore"), ("K", "List", "Backups at each destination"),
        ("L", "Log", "Log of scheduled backups"),
        ("M", "Decide", "Include or exclude large items in your home folder"),
        ("Space", "Category", "Turn the highlighted category on or off"),
        ("+", "Add Dest", "Add a destination"), ("X", "Remove", "Remove a destination"),
        ("E", "On/Off", "Enable or disable a destination"), ("F", "Profile", "Full or essentials"),
        ("T", "Test", "Test destinations"), ("S", "Schedule", "When backups run"),
        ("W", "Workspaces", "Project folders and .gitignore"), ("H", "Photos", "How Photos libraries are handled"),
        ("I", "Excludes", "Edit the exclude list"), ("P", "Passphrase", "Set the secrets passphrase"),
        ("U", "Setup", "Guided setup"), ("C", "Config", "Edit the config file"),
        ("R", "Refresh", "Read everything again")] + NAV,
}
SCREEN_TIPS = {
    "MAIN_MENU": "↑/↓ and Enter, or a number, to open a module. ? lists every key.",
    "OVERVIEW": "Status at a glance.",
    "STORAGE": "Select what to clean. Dry-Run shows what would be deleted.",
    "UPGRADES": "Select what to upgrade. Scan lists outdated software.",
    "BLUEPRINT": "1-6 run a role right away; Dry-Run shows changes first.",
    "OPTIONAL": "Enable packages, then Install.",
    "CHANNELS": "Changes here take effect at once.",
    "LOGS": "Select a run to see its log.",
    "BACKUP": "Doctor tests whether a restore would work. ? explains every key.",
}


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
            "title": "🔧 Core Blueprint Setup & Provisioning",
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
        self.status_msg = SCREEN_TIPS[self.SCREEN_MAIN]
        self.scroll = {}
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
        if y < 0 or y >= height or x < 0 or width - x - 1 <= 0:
            return
        try:
            self.stdscr.addstr(y, x, clip(str(text), width - x - 1), attr)
        except Exception:
            pass

    def _rule(self, y, label):
        """A section heading with a line across the window."""
        width = self._get_dimensions()[1]
        head = clip(f"── {label} ", width - 8)
        self._safe_addstr(y, 4, head + "─" * (width - 8 - display_width(head)), self._color_pair(1))

    def _begin(self, title):
        """Clear, draw the title and the footer. Returns (first content row, row after the last one, width)."""
        self.stdscr.clear()
        height, width = self._get_dimensions()
        title = clip(title.strip(), width - 8)
        self._safe_addstr(0, max(2, (width - display_width(title)) // 2), title, self._color_pair(1) | curses.A_BOLD)
        keys = [f"[{k}] {short}" for k, short, _ in SCREEN_KEYS[self.drawing]] + ["[?] Help"]
        lines = flow(keys, width - 8)
        top = height - 2 - len(lines)
        self._rule(top, "Keys")
        for i, line in enumerate(lines):
            self._safe_addstr(top + 1 + i, 4, line, curses.A_BOLD)
        self._safe_addstr(height - 1, 4, f"💡 {self.status_msg}", self._color_pair(3))
        return 2, top, width

    def _draw_rows(self, rows, top, bottom, focus=None, name=None):
        """Draw rows, each a list of (x, text, attr), scrolled so that row `focus` is visible.

        Without a focus the arrow keys scroll (see main_loop). Says so when rows are hidden above or below.
        """
        room = max(1, bottom - top)
        name = name or self.drawing
        first = self.scroll.get(name, 0)
        if focus is not None:
            first = min(first, focus) if focus < first + room else focus - room + 1
        first = max(0, min(first, len(rows) - room))
        self.scroll[name] = first
        for i, row in enumerate(rows[first:first + room]):
            for x, text, attr in row:
                self._safe_addstr(top + i, x, text, attr)
        right = self._get_dimensions()[1] - 3
        if first:
            self._safe_addstr(top, right, "↑", self._color_pair(3) | curses.A_BOLD)
        if first + room < len(rows):
            self._safe_addstr(bottom - 1, right, "↓", self._color_pair(3) | curses.A_BOLD)

    def _bar(self, y, x, percent, columns):
        filled = max(0, min(columns, int(percent / 100.0 * columns)))
        color = self._color_pair(5 if percent >= 90 else 3)
        return [(x, "[", 0), (x + 1, "█" * filled, color | curses.A_BOLD),
                (x + 1 + filled, "░" * (columns - filled), curses.A_DIM), (x + 1 + columns, "]", 0)]

    def show_help(self):
        """Every key of the current screen, with what it does."""
        offset = 0
        while True:
            self.stdscr.clear()
            height, width = self._get_dimensions()
            self._safe_addstr(0, 4, "Keys on this screen", self._color_pair(1) | curses.A_BOLD)
            keys = SCREEN_KEYS[self.current_screen]
            room = height - 4
            offset = max(0, min(offset, len(keys) - room))
            for i, (k, short, text) in enumerate(keys[offset:offset + room]):
                self._safe_addstr(2 + i, 4, f"[{k}]", self._color_pair(3) | curses.A_BOLD)
                self._safe_addstr(2 + i, 13, pad(short, 15), curses.A_BOLD)
                self._safe_addstr(2 + i, 29, text)
            more = "↑/↓ to scroll, " if len(keys) > room else ""
            self._safe_addstr(height - 1, 4, f"{more}any other key to close", self._color_pair(3))
            self.stdscr.refresh()
            key = self.stdscr.getch()
            if key == curses.KEY_DOWN:
                offset += 1
            elif key == curses.KEY_UP:
                offset -= 1
            elif key != curses.KEY_RESIZE:
                return

    @property
    def drawing(self):
        return self._drawing or self.current_screen

    _drawing = None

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
        self._drawing = self.SCREEN_MAIN
        top, bottom, width = self._begin("🍎 Bushel — setup, maintenance, backup and restore for macOS")
        disk = self.disk_stats
        last_run = get_last_run_status()
        lr_badge = {True: "✅ PASS", False: "❌ FAIL"}.get(last_run.get("success"), "⚪ NEVER RUN")
        ch = get_channel_settings()
        brew = self.brew_settings or get_brew_autoupdate_settings()
        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        tasks = [t for t, on in (("Pull", ch.get("auto_pull")), ("Rerun", ch.get("rerun_playbook")),
                                 ("Clean", sched_clean), ("Update", sched_upd)) if on]
        facts = [
            f"Disk: {disk['used']} / {disk['total']} ({disk['percent_used']}% used, {disk['free']} free)",
            f"Mode: {'GLOBAL' if get_bushel_env() == 'global' else 'LOCAL'}",
            f"Channel: {ch['channel'].upper()}",
            f"Last run: {lr_badge} ({last_run.get('playbook') or 'N/A'})",
            f"Daily: {format_schedule_time(sched_h, sched_m)} [{'+'.join(tasks) or 'None'}]" if loaded
            else "Daily automation: off",
            f"Brew auto-update: {'ON' if brew.get('enabled') else 'OFF'}",
        ]
        y = top
        for line in flow(facts, width - 8, " │ "):
            self._safe_addstr(y, 4, line, curses.A_BOLD)
            y += 1
        for seg in self._bar(y, 4, disk["percent_used"], min(50, width - 12)):
            self._safe_addstr(y, *seg)
        y += 1
        self._rule(y, "Modules")
        y += 1
        items = self.MAIN_MENU_ITEMS
        each = 3 if bottom - y >= 3 * len(items) else 2 if bottom - y >= 2 * len(items) else 1
        rows = []
        for idx, item in enumerate(items):
            line = f" [{item['key']}] {item['title']}"
            if idx == self.menu_cursor:
                rows.append([(4, pad(" >" + line, min(64, width - 9)), self._color_pair(4) | curses.A_BOLD)])
            else:
                rows.append([(6, line, curses.A_BOLD)])
            if each > 1:
                rows.append([(11, item["desc"], self._color_pair(3) if idx == self.menu_cursor else curses.A_DIM)])
            if each > 2:
                rows.append([(11, item["badge"], self._color_pair(6))])
        self._draw_rows(rows, y, bottom, focus=self.menu_cursor * each)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 0: OVERVIEW (same KPIs as the GUI overview & `bushel status`)
    # ==========================================================================
    def ensure_overview_loaded(self, force=False):
        if self.overview_status is None or force:
            self.overview_status = gather_full_status()
        return self.overview_status

    def draw_overview_screen(self):
        self._drawing = self.SCREEN_OVERVIEW
        st = self.ensure_overview_loaded()
        top, bottom, width = self._begin("📊 Overview (bushel status)")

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

        env_label = "GLOBAL INSTALL" if st.get("environment") == "global" else "LOCAL CHECKOUT"
        self._safe_addstr(top, 4, f"Mode: {env_label}  ({st.get('workspace_dir')})", curses.A_DIM)
        gap = bottom - top - 2 >= 3 * len(cards) + 2
        rows = []
        for title, value, sub, color in cards:
            rows.append([(4, f"{title:<20}", curses.A_BOLD), (26, value, color | curses.A_BOLD)])
            if sub:
                rows.append([(26, sub, curses.A_DIM)])
            if gap:
                rows.append([])
        rows.append([(4, f"{'Disk Capacity':<20}", curses.A_BOLD)]
                    + self._bar(0, 26, dk["percent_used"], min(50, width - 40)))
        rows.append([(26, f"{dk['percent_used']}%: {dk['used']} used / {dk['free']} free of {dk['total']}", curses.A_DIM)])
        self._draw_rows(rows, top + 2, bottom)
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
        self._drawing = self.SCREEN_STORAGE
        top, bottom, width = self._begin("🧹 Storage & Safe Disk Reclamation (bushel cleanup)")
        disk = self.disk_stats
        self._safe_addstr(top, 4, f"Disk: {disk['used']} used / {disk['free']} free of {disk['total']} "
                          f"({disk['percent_used']}%)", curses.A_BOLD)
        for seg in self._bar(top + 1, 4, disk["percent_used"], min(50, width - 12)):
            self._safe_addstr(top + 1, *seg)
        selected = sum(c.get("size_bytes", 0) for c in self.storage_categories if c["selected"])
        self._rule(top + 2, f"Selected to clean: {format_bytes(selected)}")
        name_w = max(20, min(55, width - 26))
        rows = []
        for i, cat in enumerate(self.storage_categories):
            line = f" {'[✓]' if cat['selected'] else '[ ]'} {pad(cat['name'], name_w)} {cat['size_human']:>10} "
            attr = self._color_pair(4) | curses.A_BOLD if i == self.storage_cursor else (
                self._color_pair(2) if cat["selected"] else curses.A_NORMAL)
            rows.append([(4, line, attr)])
        self._draw_rows(rows, top + 3, bottom, focus=self.storage_cursor)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 3: UPGRADE & SOFTWARE MAINTENANCE SCREEN (`bushel update`)
    # ==========================================================================
    def draw_upgrade_screen(self):
        self._drawing = self.SCREEN_UPGRADES
        top, bottom, width = self._begin("🔄 Software & Package Upgrades (bushel update)")
        sched_h, sched_m, _, sched_upd = get_current_schedule()
        on = is_launchagent_loaded() and sched_upd
        self._safe_addstr(top, 4, f"Daily updates: {format_schedule_time(sched_h, sched_m) if on else 'off'}",
                          self._color_pair(2 if on else 5) | curses.A_BOLD)
        chosen = sum(1 for t in self.upgrade_targets if t["selected"])
        self._rule(top + 2, f"Selected: {chosen} of {len(self.upgrade_targets)}")
        name_w = max(24, min(48, width // 2 - 8))
        rows = []
        for i, target in enumerate(self.upgrade_targets):
            line = f" {'[✓]' if target['selected'] else '[ ]'} {pad(target['name'], name_w)} {target['desc']} "
            attr = self._color_pair(4) | curses.A_BOLD if i == self.upgrade_cursor else (
                self._color_pair(2) if target["selected"] else curses.A_NORMAL)
            rows.append([(4, clip(line, width - 8), attr)])
        self._draw_rows(rows, top + 3, bottom, focus=self.upgrade_cursor)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 4: CORE BLUEPRINT SETUP SCREEN (`bushel setup`)
    # ==========================================================================
    def draw_blueprint_screen(self):
        self._drawing = self.SCREEN_BLUEPRINT
        cat = self.ensure_catalog_loaded()
        top, bottom, width = self._begin("🔧 Core Blueprint Setup (bushel setup)")
        items = cat.get("core", [])
        exts = cat.get("vscode_extensions", [])
        self._safe_addstr(top, 4, f"Core: {cat['core_installed_count']} / {cat['core_total_count']} installed  │  "
                          f"VS Code extensions: {sum(1 for e in exts if e.get('installed'))} / {len(exts)} installed",
                          self._color_pair(2) | curses.A_BOLD)
        chosen = sum(1 for it in items if self.blueprint_selections.get(it["id"], True))
        self._rule(top + 1, f"Selected: {chosen} of {len(items)}")
        name_w = max(24, min(44, width - 56))
        rows = []
        for i, item in enumerate(items):
            sel = self.blueprint_selections.get(item["id"], True)
            badge = "✅ Installed" if item.get("installed") else "⚪ Missing  "
            line = (f" {'[✓]' if sel else '[ ]'} {badge} │ {pad(item['name'], name_w)} │ {pad(item['category'], 22)} "
                    f"[{','.join(item.get('tags', []))}] ")
            attr = self._color_pair(4) | curses.A_BOLD if i == self.blueprint_cursor else (
                self._color_pair(2) if item.get("installed") else self._color_pair(3))
            rows.append([(4, clip(line, width - 8), attr)])
        self._draw_rows(rows, top + 2, bottom, focus=self.blueprint_cursor)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 5: OPTIONAL SOFTWARE CATALOG SCREEN (`bushel optional`)
    # ==========================================================================
    def draw_optional_screen(self):
        self._drawing = self.SCREEN_OPTIONAL
        cat = self.ensure_catalog_loaded()
        items = self.get_filtered_optional_items()
        self.optional_cursor = max(0, min(self.optional_cursor, len(items) - 1))
        top, bottom, width = self._begin("🧩 Optional Software Catalog (bushel optional)")
        self._safe_addstr(top, 4, f"{cat['optional_installed_count']} installed, {cat['optional_enabled_count']} enabled "
                          f"of {cat['optional_total_count']}", self._color_pair(2) | curses.A_BOLD)
        self._rule(top + 1, f"Filter: {self.optional_filter}" if self.optional_filter else "Packages")
        rows = []
        for i, item in enumerate(items):
            line = (f" {'[✓]' if item.get('enabled') else '[ ]'} {pad(item['id'], 20)} "
                    f"{'✅' if item.get('installed') else '⚪'} {pad(item['name'], 22)} ({item['category']}) "
                    f"{item.get('description', '')} ")
            attr = self._color_pair(4) | curses.A_BOLD if i == self.optional_cursor else (
                self._color_pair(2) if item.get("enabled") else curses.A_NORMAL)
            rows.append([(4, clip(line, width - 8), attr)])
        self._draw_rows(rows or [[(6, "No package matches the filter.", self._color_pair(3))]], top + 2, bottom,
                        focus=self.optional_cursor)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 6: CHANNELS, BREW AUTO-UPDATE & SCHEDULER (`channel`, `brew-autoupdate`, `schedule`)
    # ==========================================================================
    def draw_channels_screen(self):
        self._drawing = self.SCREEN_CHANNELS
        ch = self.ensure_channel_loaded()
        br = self.brew_settings
        sched_h, sched_m, clean, upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        top, bottom, width = self._begin("📡 Channels, Homebrew Auto-Update & Daily Schedule")
        onoff = lambda v: "✅ ON" if v else "❌ OFF"  # noqa: E731
        rows = []

        def section(title, facts):
            head = clip(f"── {title} ", width - 8)
            rows.append([(4, head + "─" * (width - 8 - display_width(head)), self._color_pair(1))])
            for line in flow(facts, width - 10, "  │  "):
                rows.append([(6, line, curses.A_BOLD)])

        git = ch["git"]
        section("Release channel (bushel channel)", [
            f"Active: {ch['active_channel'].upper()} → {ch['target_tag']}",
            f"Git: {git['branch']} @ {git['commit']}", f"Tag: {git['tag']}", f"Manifest: {ch['manifest_source']}"])
        for name in VALID_CHANNELS:
            info = ch.get("available_channels", {}).get(name, {})
            active = name == ch["active_channel"]
            rows.append([(6, f"{'●' if active else '○'} {name:<7} {info.get('tag', 'N/A'):<14} {info.get('description', '')}",
                          self._color_pair(2) | curses.A_BOLD if active else curses.A_NORMAL)])
        rows.append([])
        section("Homebrew auto-update (bushel brew-autoupdate)", [
            f"Auto-update: {onoff(br['enabled'])}", f"Every {br['interval_seconds']}s",
            f"Greedy casks: {onoff(br['greedy_casks'])}", f"Prune: {onoff(br['cleanup_prune_all'])}",
            f"Native tap: {'running' if br.get('native_autoupdate_running') else 'not set up'}"])
        rows.append([])
        section("Daily schedule (bushel schedule)", [
            f"{format_schedule_time(sched_h, sched_m)}", f"Job: {'🟢 loaded' if loaded else '🔴 not loaded'}",
            f"Auto-pull: {onoff(ch['auto_pull'])}", f"Rerun setup: {onoff(ch['rerun_playbook'])}",
            f"Cleanup: {onoff(clean)}", f"Updates: {onoff(upd)}"])
        self._draw_rows(rows, top, bottom)
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 7: LOGS, RUN HISTORY & MANUAL PLAYBOOK RUN (`bushel logs` & `bushel run`)
    # ==========================================================================
    def draw_logs_screen(self):
        self._drawing = self.SCREEN_LOGS
        if self.current_log_data is None:
            self.refresh_logs_data()
        top, bottom, width = self._begin("📜 Run History & Logs (bushel logs / bushel run)")
        self._rule(top, "Runs")
        room = max(3, min(8, (bottom - top - 2) // 2))
        rows = []
        for i, h in enumerate(self.run_history):
            ok = h.get("success")
            badge = "✅ PASS" if ok is True else "🔄 RUN " if h.get("status") == "running" else "❌ FAIL"
            name = h.get("playbook", "N/A") + (" [DRY]" if h.get("dry_run") else "")
            line = (f" {badge} {h.get('started_at', '')[:16]:<16} {pad(name, 20)} {h.get('duration_seconds', 0):>6}s "
                    f"{h.get('channel', 'stable'):<6} {h.get('run_id', 'N/A')} ")
            attr = self._color_pair(4) | curses.A_BOLD if i == self.logs_cursor else (
                curses.A_NORMAL if ok is None else self._color_pair(2 if ok else 5))
            rows.append([(4, clip(line, width - 8), attr)])
        self._draw_rows(rows or [[(6, "No playbook runs recorded yet.", curses.A_DIM)]], top + 1, top + 1 + room,
                        focus=self.logs_cursor, name="LOGS_RUNS")
        data = self.current_log_data or {}
        y = top + 1 + room
        self._rule(y, f"Log: {data.get('log_file') or 'none'}")
        lines = data.get("lines") or (data.get("content") or "No log file found.").splitlines()
        for i, line in enumerate(lines[-max(1, bottom - y - 1):]):
            self._safe_addstr(y + 1 + i, 4, line.replace("\t", "    "))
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
            if sync_res.get("error"):
                print(f"  ⚠ Not updated: {sync_res['error']}")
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
        if not res.get("synced"):
            print(f"\n❌ Not updated: {res.get('error') or 'see the steps above'}")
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
                    print("\n⚠No LaunchAgent plist found to unload.")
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
            if key == ord("?"):
                self.show_help()
                continue
            if key in (curses.KEY_UP, curses.KEY_DOWN) and self.current_screen in (self.SCREEN_OVERVIEW,
                                                                                   self.SCREEN_CHANNELS):
                step = 1 if key == curses.KEY_DOWN else -1
                self.scroll[self.current_screen] = max(0, self.scroll.get(self.current_screen, 0) + step)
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
        if screen_name in (self.SCREEN_BLUEPRINT, self.SCREEN_OPTIONAL):
            self.ensure_catalog_loaded()
        elif screen_name == self.SCREEN_CHANNELS:
            self.ensure_channel_loaded()
        elif screen_name == self.SCREEN_OVERVIEW:
            self.ensure_overview_loaded(force=True)
        elif screen_name == self.SCREEN_BACKUP:
            self.ensure_backup_loaded(force=True)
        elif screen_name == self.SCREEN_LOGS:
            self.refresh_logs_data()
        self.scroll.pop(screen_name, None)
        self.status_msg = SCREEN_TIPS[screen_name]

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
            return "⚠CONFIG ERROR", bk["error"], self._color_pair(5)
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
                                    "setup": bsu.setup_checklist(cfg), "doctor": doctor.last_result()}
            except bc.ConfigError as e:
                self.backup_data = {"cfg": None, "status": bm.get_backup_status(), "categories": [], "error": str(e),
                                    "setup": None, "doctor": None}
        return self.backup_data

    def draw_backup_screen(self):
        self._drawing = self.SCREEN_BACKUP
        data = self.ensure_backup_loaded()
        st, cfg = data["status"], data["cfg"]
        top, bottom, width = self._begin("💾 Backup & Restore (bushel backup / restore / doctor)")
        ok, warn, bad = self._color_pair(2), self._color_pair(3), self._color_pair(5)
        rows = []

        def rule(label):
            head = clip(f"── {label} ", width - 8)
            rows.append([(4, head + "─" * (width - 8 - display_width(head)), self._color_pair(1))])

        if data["error"]:
            rows.append([(4, f"❌ Config error: {data['error']}  ([C] edit config)", bad | curses.A_BOLD)])
        doc = data.get("doctor")
        if doc:
            icon, color = {"ok": ("✅", ok), "warn": ("🟡", warn)}.get(doc["status"], ("❌", bad))
            rows.append([(4, f"{icon} {doc['summary']}  (doctor, {doc['checked_at'].replace('T', ' ')[:16]})",
                          color | curses.A_BOLD)])
            for c in [c for c in doc["checks"] if c["status"] == "fail"][:3]:
                rows.append([(7, f"{c['title']}: {c['detail']}", bad)])
        else:
            rows.append([(4, "○ Not checked yet: press [Y] to test whether a restore would work", warn)])
        for u in st.get("undecided", []):
            rows.append([(4, f"❓ Needs a decision, not backed up: {u['path']} ({bm.human_bytes(u['bytes'])})  [M]", warn)])
        if cfg and not cfg["categories"].get("home"):
            rows.append([(4, "○ The rest of your home folder is not backed up: turn on category home", warn)])
        setup = data.get("setup")
        if setup and not setup.get("complete"):
            rows.append([(4, f"🧭 Setup incomplete (next: {setup['next_step']}): press [U]", warn | curses.A_BOLD)])
        lr, sch = st.get("last_run") or {}, st["schedule"]
        for line in flow([f"Machine: {st['machine_id']}",
                          f"Schedule: {sch['description']} [{'LOADED' if sch['loaded'] else 'NOT LOADED'}]",
                          f"Passphrase: {'in Keychain' if st['passphrase_set'] else 'NOT SET'}",
                          f"Last run: {(lr.get('finished_at') or 'never').replace('T', ' ')[:16]} {lr.get('status', '')}"],
                         width - 8, "  │  "):
            rows.append([(4, line, curses.A_DIM)])
        rule("Destinations")
        if not st["destinations"]:
            rows.append([(6, "None yet. Press [+] to add a NAS, folder, iCloud Drive or OneDrive.", curses.A_DIM)])
        for d in st["destinations"]:
            last = (d.get("last_success") or "never").replace("T", " ")[:16]
            color = ok if d.get("status") == "ok" else bad if d.get("status") in ("failed", "missed") else (
                warn if d.get("status") == "partial" else curses.A_NORMAL)
            rows.append([(6, f"{'●' if d['enabled'] else '○'} {pad(d['name'], 12)} {d['type']:<8} {d.get('profile') or '':<10} "
                          f"{str(d.get('status')).upper():<8} {'DUE ' if d['due'] else ''}last OK {last}  "
                          f"{d.get('target') or ''}", color if d["enabled"] else curses.A_DIM)])
        rule("Categories (★ = also sent to essentials destinations)")
        focus = None
        for i, c in enumerate(data["categories"]):
            if i == self.backup_cursor:
                focus = len(rows)
            row = f"[{'x' if c['enabled'] else ' '}] {c['id']:<14}{'★' if c['essential'] else ' '} {c['label']}"
            rows.append([(6, clip(row, width - 10),
                          self._color_pair(4) | curses.A_BOLD if i == self.backup_cursor else curses.A_NORMAL)])
        if cfg:
            ws = cfg["workspaces"]
            rows.append([(6, f"Workspaces: {', '.join(ws['roots']) or '(none)'}  .gitignore: "
                          f"{'ON' if ws['respect_gitignore'] else 'OFF'}", curses.A_DIM)])
        # at the first or last category, show everything above or below it too
        if focus is not None and self.backup_cursor == 0 and focus < bottom - top:
            focus = 0
        elif focus is not None and self.backup_cursor == len(data["categories"]) - 1:
            focus = len(rows) - 1
        self._draw_rows(rows, top, bottom, focus=focus)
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
            return "Verify: in sync." if all(r.get("ok") for r in results) else "Verify: problems found."
        return self._backup_session("🧪 Verify Backup", go)

    def backup_doctor(self):
        def go():
            res = doctor.run(progress=self._progress)
            doctor.print_human(res)
            return f"Doctor: {res['summary']}."
        return self._backup_session("🩺 Doctor", go)

    def backup_decide_home(self):
        def go():
            cfg = bc.load_config()
            items = bm.undecided_items(cfg, bm.display_state()[0])
            if not items:
                return "Nothing needs a decision."
            for u in items:
                print(f"\n{u['path']}: {bm.human_bytes(u['bytes'])}, {u['files']} files")
                a = self._ask("(i)nclude, (e)xclude, or Enter to decide later", "").lower()[:1]
                if a in ("i", "e"):
                    bc.decide_home(cfg, [u["path"]], a == "i")
                    self._save_backup_cfg(cfg)
            return "Saved. Included items are copied by the next backup."
        return self._backup_session("❓ Needs a decision", go)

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
            print(f"{'✅' if r['ok'] else '⚠'} {name}: {r['message']}")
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
            print("⚠ Also save it in a password manager: the new Mac needs it to restore secrets.")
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
                             skip_secrets=not dry and not passphrase, install_software=install, overwrite=overwrite,
                             progress=self._progress,
                             ask_passphrase=lambda: getpass.getpass("Passphrase of this backup (blank = skip secrets): ") or None)
            rm.print_human(res)
            rm.offer_scripts(res, lambda q: self._ask_yes(q, False))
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
            "y": self.backup_doctor,
            "m": self.backup_decide_home,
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
