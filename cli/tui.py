#!/usr/bin/env python3
"""
Interactive Terminal User Interface (TUI) for macOS Maintenance, Upgrades & Storage Suite
"""

import os
import sys
import re
import subprocess
import curses
import shutil

# Ensure local cli modules can be imported
CLI_DIR = os.path.dirname(os.path.abspath(__file__))
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

from disk_scanner import get_disk_summary, get_category_sizes, format_bytes

WORKSPACE_DIR = os.path.dirname(CLI_DIR)
PLAYBOOKS_DIR = os.path.join(WORKSPACE_DIR, "playbooks")
SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")
PLIST_PATH = os.path.expanduser("~/Library/LaunchAgents/io.bushel.maintenance.plist")


def get_current_schedule():
    """Read current schedule and task toggles from group_vars/all.yml or fallback."""
    hour, minute = 9, 0
    cleanup_enabled = True
    updates_enabled = True

    if os.path.exists(VARS_FILE):
        try:
            with open(VARS_FILE, "r") as f:
                content = f.read()
            h_match = re.search(r"schedule_daily_hour:\s*(\d+)", content)
            m_match = re.search(r"schedule_daily_minute:\s*(\d+)", content)
            c_match = re.search(r"schedule_include_cleanup:\s*(true|false)", content, re.IGNORECASE)
            u_match = re.search(r"schedule_include_updates:\s*(true|false)", content, re.IGNORECASE)

            if h_match:
                hour = int(h_match.group(1))
            if m_match:
                minute = int(m_match.group(1))
            if c_match:
                cleanup_enabled = c_match.group(1).lower() == "true"
            if u_match:
                updates_enabled = u_match.group(1).lower() == "true"
        except Exception:
            pass
    return hour, minute, cleanup_enabled, updates_enabled


def update_schedule_in_vars(hour=None, minute=None, cleanup_enabled=None, updates_enabled=None):
    """Persist schedule time and task toggles in group_vars/all.yml."""
    if not os.path.exists(VARS_FILE):
        return
    with open(VARS_FILE, "r") as f:
        content = f.read()

    if hour is not None:
        content = re.sub(r"schedule_daily_hour:\s*\d+", f"schedule_daily_hour: {hour}", content)
    if minute is not None:
        content = re.sub(r"schedule_daily_minute:\s*\d+", f"schedule_daily_minute: {minute}", content)
    if cleanup_enabled is not None:
        val_str = "true" if cleanup_enabled else "false"
        if re.search(r"schedule_include_cleanup:\s*(true|false)", content, re.IGNORECASE):
            content = re.sub(r"schedule_include_cleanup:\s*(true|false)", f"schedule_include_cleanup: {val_str}", content, flags=re.IGNORECASE)
        else:
            content += f"\nschedule_include_cleanup: {val_str}\n"
    if updates_enabled is not None:
        val_str = "true" if updates_enabled else "false"
        if re.search(r"schedule_include_updates:\s*(true|false)", content, re.IGNORECASE):
            content = re.sub(r"schedule_include_updates:\s*(true|false)", f"schedule_include_updates: {val_str}", content, flags=re.IGNORECASE)
        else:
            content += f"\nschedule_include_updates: {val_str}\n"

    with open(VARS_FILE, "w") as f:
        f.write(content)


def is_launchagent_loaded():
    """Check if launchd has io.bushel.maintenance loaded."""
    try:
        res = subprocess.run(["launchctl", "list"], capture_output=True, text=True)
        return "io.bushel.maintenance" in res.stdout
    except Exception:
        return False


def parse_time_input(raw_input):
    """Parse flexible time strings like '09:30', '14:00', '9pm', '9:30 AM', '21:00'."""
    raw = str(raw_input).strip().lower()
    is_pm = "pm" in raw
    is_am = "am" in raw
    cleaned = raw.replace("am", "").replace("pm", "").strip()

    if ":" in cleaned:
        parts = cleaned.split(":")
        if len(parts) != 2:
            return None
        try:
            h = int(parts[0])
            m = int(parts[1])
        except ValueError:
            return None
    else:
        try:
            h = int(cleaned)
            m = 0
        except ValueError:
            return None

    if is_pm and h < 12:
        h += 12
    elif is_am and h == 12:
        h = 0

    if 0 <= h <= 23 and 0 <= m <= 59:
        return h, m
    return None


def format_schedule_time(hour, minute):
    """Format hour and minute into human readable 12h & 24h string."""
    period = "AM" if hour < 12 else "PM"
    h12 = hour % 12
    if h12 == 0:
        h12 = 12
    return f"{h12}:{minute:02d} {period} ({hour:02d}:{minute:02d})"


def check_outdated_software():
    """Scan and display outdated software across package managers (CLI / TUI compatible)."""
    print("\n" + "=" * 75)
    print("🔍 SCANNING FOR OUTDATED SOFTWARE & PACKAGES...")
    print("=" * 75 + "\n")

    print("🍺 1. Homebrew Formulae & Casks (brew outdated --greedy):")
    try:
        res = subprocess.run(["brew", "outdated", "--greedy"], capture_output=True, text=True, timeout=30)
        if res.stdout.strip():
            print(res.stdout)
        else:
            print("   ✅ All Homebrew formulas and casks are up to date.")
    except Exception as e:
        print(f"   ⚠️ Homebrew check skipped: {e}")

    print("\n🍎 2. Mac App Store (mas outdated):")
    if shutil.which("mas"):
        try:
            res = subprocess.run(["mas", "outdated"], capture_output=True, text=True, timeout=20)
            if res.stdout.strip():
                print(res.stdout)
            else:
                print("   ✅ All Mac App Store applications are up to date.")
        except Exception as e:
            print(f"   ⚠️ mas check error: {e}")
    else:
        print("   ℹ️ 'mas' CLI not installed yet (will auto-install on first MAS update run).")

    print("\n🏢 3. Standalone Microsoft Apps (msupdate --list):")
    msupdate_path = "/Library/Application Support/Microsoft/MAU2.0/Microsoft AutoUpdate.app/Contents/MacOS/msupdate"
    if os.path.exists(msupdate_path):
        try:
            res = subprocess.run([msupdate_path, "--list"], capture_output=True, text=True, timeout=20)
            if "No updates available" in res.stdout or not res.stdout.strip():
                print("   ✅ All Microsoft applications are up to date.")
            else:
                print(res.stdout)
        except Exception as e:
            print(f"   ⚠️ msupdate check error: {e}")
    else:
        print("   ℹ️ Microsoft AutoUpdate not found.")

    print("\n🐍 4. Python pipx Packages (pipx list):")
    if shutil.which("pipx"):
        try:
            res = subprocess.run(["pipx", "list", "--short"], capture_output=True, text=True, timeout=10)
            print(res.stdout if res.stdout.strip() else "   ℹ️ No pipx packages installed.")
        except Exception as e:
            print(f"   ⚠️ pipx error: {e}")

    print("\n⚡ 5. Astral uv Tools (uv tool list):")
    if shutil.which("uv"):
        try:
            res = subprocess.run(["uv", "tool", "list"], capture_output=True, text=True, timeout=10)
            print(res.stdout if res.stdout.strip() else "   ℹ️ No uv tools installed.")
        except Exception as e:
            print(f"   ⚠️ uv tool error: {e}")

    print("\n🛡️ 6. macOS Apple System Software (softwareupdate -l):")
    try:
        res = subprocess.run(["softwareupdate", "-l"], capture_output=True, text=True, timeout=30)
        if "No new software available" in res.stdout or "No new software available" in res.stderr:
            print("   ✅ macOS system software is up to date.")
        else:
            print(res.stdout or res.stderr)
    except Exception as e:
        print(f"   ⚠️ softwareupdate error: {e}")

    print("\n" + "=" * 75)


def get_default_upgrade_targets():
    """Return default selectable software upgrade categories."""
    return [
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


class MacSuiteTUI:
    # Screen states
    SCREEN_MAIN = "MAIN_MENU"
    SCREEN_STORAGE = "STORAGE"
    SCREEN_UPGRADES = "UPGRADES"

    def __init__(self, stdscr):
        self.stdscr = stdscr
        self.current_screen = self.SCREEN_MAIN
        
        # Cursor positions for each screen
        self.menu_cursor = 0
        self.storage_cursor = 0
        self.upgrade_cursor = 0
        
        # Data
        self.disk_stats = get_disk_summary()
        self.storage_categories = get_category_sizes()
        self.upgrade_targets = get_default_upgrade_targets()
        
        # Status line message
        self.status_msg = "Use [↑/↓] or [1/2] to select, [Enter] to open module, [Q] to quit."
        self.init_colors()

    def init_colors(self):
        try:
            curses.curs_set(0)
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)     # Header / accent / titles
            curses.init_pair(2, curses.COLOR_GREEN, -1)    # Success / selected / active
            curses.init_pair(3, curses.COLOR_YELLOW, -1)   # Warning / hotkeys / highlight text
            curses.init_pair(4, curses.COLOR_WHITE, curses.COLOR_BLUE) # Highlight bar
            curses.init_pair(5, curses.COLOR_RED, -1)      # Danger / inactive / quit
            curses.init_pair(6, curses.COLOR_MAGENTA, -1)  # Special items / secondary accent
            curses.init_pair(7, curses.COLOR_WHITE, -1)    # Normal text
        except Exception:
            pass

    # ==========================================================================
    # Screen 1: MAIN MENU
    # ==========================================================================
    def draw_main_menu(self):
        self.stdscr.clear()
        height, width = self.stdscr.getmaxyx()

        # 1. Header Banner
        header = " 🍎 macOS Ansible Setup, Maintenance & Disk Suite "
        self.stdscr.attron(curses.color_pair(1) | curses.A_BOLD)
        self.stdscr.addstr(1, max(2, (width - len(header)) // 2), header)
        self.stdscr.attroff(curses.color_pair(1) | curses.A_BOLD)

        # 2. System Status Box (Disk gauge + Daily Schedule)
        disk = self.disk_stats
        gauge_y = 3
        meter_width = min(40, max(20, width - 45))
        filled = int((disk["percent_used"] / 100.0) * meter_width)
        bar = "█" * filled + "░" * (meter_width - filled)

        stat_line = f"Disk: {disk['used']} used / {disk['free']} free of {disk['total']} ({disk['percent_used']}%)"
        self.stdscr.addstr(gauge_y, 4, stat_line, curses.A_BOLD)

        self.stdscr.addstr(gauge_y + 1, 4, "[")
        self.stdscr.addstr(gauge_y + 1, 5, bar[:filled], curses.color_pair(3) | curses.A_BOLD)
        self.stdscr.addstr(gauge_y + 1, 5 + filled, bar[filled:], curses.A_DIM)
        self.stdscr.addstr(gauge_y + 1, 5 + meter_width, "]")

        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        tasks_summary = []
        if sched_clean:
            tasks_summary.append("Clean")
        if sched_upd:
            tasks_summary.append("Update")
        tasks_str = "+".join(tasks_summary) if tasks_summary else "None"
        sched_status = f"⏰ Daily Automation: {format_schedule_time(sched_h, sched_m)} [{tasks_str}]" if loaded else "⏰ Daily Automation: Inactive"
        sched_color = curses.color_pair(2) if loaded else curses.color_pair(5)

        self.stdscr.addstr(gauge_y + 1, 5 + meter_width + 3, f"[{sched_status}]", sched_color | curses.A_BOLD)

        # 3. Main Menu Items Section
        menu_y = gauge_y + 4
        self.stdscr.addstr(menu_y, 4, "── Main Functions ───────────────────────────────────────────────", curses.color_pair(1))

        menu_items = [
            {
                "key": "1",
                "title": "🔄 Upgrades & Software Maintenance",
                "desc": "Upgrade Homebrew (formulas & casks), Mac App Store, Microsoft apps, and dev CLI tools.",
                "badge": "Homebrew • MAS • Microsoft MAU • uv • pipx • npm • gh",
            },
            {
                "key": "2",
                "title": "🧹 Storage & Safe Disk Reclamation",
                "desc": "Safely reclaim space from Lume VMs, Podman/Docker, Xcode DerivedData, dev caches & /tmp.",
                "badge": "Lume • Containers • Xcode • Dev Caches • /tmp • HTML Report",
            },
        ]

        curr_y = menu_y + 2
        for idx, item in enumerate(menu_items):
            is_selected = (idx == self.menu_cursor)
            
            # Card header line
            prefix = f" [{item['key']}] "
            title_line = f"{prefix} {item['title']:<62}"
            
            if is_selected:
                self.stdscr.attron(curses.color_pair(4) | curses.A_BOLD)
                self.stdscr.addstr(curr_y, 4, f" > {title_line}")
                self.stdscr.attroff(curses.color_pair(4) | curses.A_BOLD)
            else:
                self.stdscr.addstr(curr_y, 4, f"   {prefix}", curses.color_pair(3) | curses.A_BOLD)
                self.stdscr.addstr(curr_y, 4 + len(prefix) + 3, item['title'], curses.A_BOLD)

            # Card description line
            desc_line = f"      {item['desc']}"
            if len(desc_line) > width - 6:
                desc_line = desc_line[:width - 9] + "..."
            self.stdscr.addstr(curr_y + 1, 4, desc_line, curses.A_DIM if not is_selected else curses.color_pair(3))

            # Card badge
            badge_line = f"      🏷️  {item['badge']}"
            if len(badge_line) > width - 6:
                badge_line = badge_line[:width - 9] + "..."
            self.stdscr.addstr(curr_y + 2, 4, badge_line, curses.color_pair(6))

            curr_y += 4

        # 4. Global Actions / Shortcuts
        actions_y = max(curr_y + 1, height - 5)
        self.stdscr.addstr(actions_y, 4, "── Actions & Settings ───────────────────────────────────────────", curses.color_pair(1))

        hotkeys = [
            ("[1] Upgrades", curses.color_pair(6)),
            ("[2] Storage", curses.color_pair(2)),
            ("[S] Scheduler", curses.color_pair(3)),
            ("[R] HTML Report", curses.color_pair(1)),
            ("[Q] Quit", curses.color_pair(5)),
        ]
        hk_str = "    ".join([name for name, _ in hotkeys])
        self.stdscr.addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        # 5. Status Line
        self.stdscr.addstr(height - 2, 4, f"💡 {self.status_msg[:width-8]}", curses.color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 2: STORAGE / DISK CLEANUP SCREEN
    # ==========================================================================
    def draw_storage_screen(self):
        self.stdscr.clear()
        height, width = self.stdscr.getmaxyx()

        # 1. Header Banner
        header = " 🧹 macOS Storage & Safe Disk Reclamation "
        self.stdscr.attron(curses.color_pair(1) | curses.A_BOLD)
        self.stdscr.addstr(1, max(2, (width - len(header)) // 2), header)
        self.stdscr.attroff(curses.color_pair(1) | curses.A_BOLD)

        # 2. Disk Usage Gauge
        disk = self.disk_stats
        gauge_y = 3
        meter_width = min(50, max(20, width - 35))
        filled = int((disk["percent_used"] / 100.0) * meter_width)
        bar = "█" * filled + "░" * (meter_width - filled)

        stat_line = f"Disk: {disk['used']} used / {disk['free']} free of {disk['total']} ({disk['percent_used']}%)"
        self.stdscr.addstr(gauge_y, 4, stat_line, curses.A_BOLD)

        self.stdscr.addstr(gauge_y + 1, 4, "[")
        self.stdscr.addstr(gauge_y + 1, 5, bar[:filled], curses.color_pair(3) | curses.A_BOLD)
        self.stdscr.addstr(gauge_y + 1, 5 + filled, bar[filled:], curses.A_DIM)
        self.stdscr.addstr(gauge_y + 1, 5 + meter_width, "]")

        # 3. Section Title & Total Reclaimable Indicator
        selected_size = sum(c.get("size_bytes", 0) for c in self.storage_categories if c["selected"])
        reclaim_str = f"Selected to Clean: {format_bytes(selected_size)}"

        self.stdscr.addstr(gauge_y + 3, 4, "── Reclaimable Categories & Clean Targets ─────── ", curses.color_pair(1))
        self.stdscr.addstr(gauge_y + 3, 52, f"[{reclaim_str}]", curses.color_pair(2) | curses.A_BOLD)

        # 4. Render Category Checklist
        start_y = gauge_y + 5
        for i, cat in enumerate(self.storage_categories):
            y = start_y + i
            if y >= height - 7:
                break

            checkbox = "[✓]" if cat["selected"] else "[ ]"
            line = f" {checkbox} {cat['name']:<55} {cat['size_human']:>10} "

            if i == self.storage_cursor:
                self.stdscr.attron(curses.color_pair(4) | curses.A_BOLD)
                self.stdscr.addstr(y, 4, line)
                self.stdscr.attroff(curses.color_pair(4) | curses.A_BOLD)
            else:
                color = curses.color_pair(2) if cat["selected"] else curses.A_DIM
                self.stdscr.addstr(y, 4, f" {checkbox} ", color | curses.A_BOLD)
                self.stdscr.addstr(y, 9, f"{cat['name']:<55}", curses.A_NORMAL)
                self.stdscr.addstr(y, 65, f"{cat['size_human']:>10}", curses.color_pair(3) | curses.A_BOLD)

        # 5. Hotkeys & Actions
        actions_y = height - 5
        self.stdscr.addstr(actions_y, 4, "── Actions ────────────────────────────────────────────────────────", curses.color_pair(1))

        hotkeys = [
            ("[C] Clean Selected", curses.color_pair(2)),
            ("[D] Dry-Run", curses.color_pair(3)),
            ("[A] Toggle All", curses.color_pair(6)),
            ("[R] HTML Report", curses.color_pair(1)),
            ("[B] Back to Menu", curses.color_pair(3)),
            ("[Q] Quit", curses.color_pair(5)),
        ]
        hk_str = "  ".join([name for name, _ in hotkeys])
        self.stdscr.addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        # 6. Status Line
        self.stdscr.addstr(height - 2, 4, f"💡 {self.status_msg[:width-8]}", curses.color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Screen 3: UPGRADE & SOFTWARE MAINTENANCE SCREEN
    # ==========================================================================
    def draw_upgrade_screen(self):
        self.stdscr.clear()
        height, width = self.stdscr.getmaxyx()

        # 1. Header Banner
        header = " 🔄 macOS Software & Package Upgrade Center "
        self.stdscr.attron(curses.color_pair(1) | curses.A_BOLD)
        self.stdscr.addstr(1, max(2, (width - len(header)) // 2), header)
        self.stdscr.attroff(curses.color_pair(1) | curses.A_BOLD)

        # 2. Status Banner / Summary
        sched_h, sched_m, sched_clean, sched_upd = get_current_schedule()
        loaded = is_launchagent_loaded()
        sched_text = f"⏰ Daily Automation: {format_schedule_time(sched_h, sched_m)}" if (loaded and sched_upd) else "⏰ Daily Updates: Disabled / Off"
        sched_color = curses.color_pair(2) if (loaded and sched_upd) else curses.color_pair(5)

        banner_y = 3
        self.stdscr.addstr(banner_y, 4, "Ecosystems: Homebrew • App Store • Microsoft MAU • pipx • uv • npm • gh", curses.A_BOLD)
        self.stdscr.addstr(banner_y + 1, 4, f"[{sched_text}]", sched_color | curses.A_BOLD)

        # 3. Section Title & Selection Count
        selected_count = sum(1 for t in self.upgrade_targets if t["selected"])
        total_count = len(self.upgrade_targets)
        count_str = f"Selected: {selected_count} of {total_count} targets"

        self.stdscr.addstr(banner_y + 3, 4, "── Software Upgrade Targets ───────────────────── ", curses.color_pair(1))
        self.stdscr.addstr(banner_y + 3, 52, f"[{count_str}]", curses.color_pair(2) | curses.A_BOLD)

        # 4. Render Upgrade Targets Checklist
        start_y = banner_y + 5
        for i, target in enumerate(self.upgrade_targets):
            y = start_y + i
            if y >= height - 7:
                break

            checkbox = "[✓]" if target["selected"] else "[ ]"
            line = f" {checkbox} {target['name']:<50} {target['desc'][:width-60]:<25} "

            if i == self.upgrade_cursor:
                self.stdscr.attron(curses.color_pair(4) | curses.A_BOLD)
                self.stdscr.addstr(y, 4, line)
                self.stdscr.attroff(curses.color_pair(4) | curses.A_BOLD)
            else:
                color = curses.color_pair(2) if target["selected"] else curses.A_DIM
                self.stdscr.addstr(y, 4, f" {checkbox} ", color | curses.A_BOLD)
                self.stdscr.addstr(y, 9, f"{target['name']:<50}", curses.A_NORMAL)
                self.stdscr.addstr(y, 60, f"{target['desc']}", curses.A_DIM)

        # 5. Hotkeys & Actions
        actions_y = height - 5
        self.stdscr.addstr(actions_y, 4, "── Actions ────────────────────────────────────────────────────────", curses.color_pair(1))

        hotkeys = [
            ("[U/Enter] Upgrade Selected", curses.color_pair(2)),
            ("[S] Scan Outdated", curses.color_pair(3)),
            ("[A] Toggle All", curses.color_pair(6)),
            ("[B] Back to Menu", curses.color_pair(3)),
            ("[Q] Quit", curses.color_pair(5)),
        ]
        hk_str = "  ".join([name for name, _ in hotkeys])
        self.stdscr.addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        # 6. Status Line
        self.stdscr.addstr(height - 2, 4, f"💡 {self.status_msg[:width-8]}", curses.color_pair(3))
        self.stdscr.refresh()

    # ==========================================================================
    # Action Handlers: Ansible & Scripts Execution
    # ==========================================================================
    def run_ansible_cleanup(self, tags, dry_run=False):
        """Execute cleanup.yml playbook with selected tags."""
        curses.endwin()
        print("\n" + "=" * 75)
        action_name = "DRY-RUN / PREVIEW" if dry_run else "EXECUTING STORAGE CLEANUP"
        print(f"🚀 {action_name} for tags: {', '.join(tags)}")
        print("=" * 75 + "\n")

        cmd = [
            "ansible-playbook",
            os.path.join(PLAYBOOKS_DIR, "cleanup.yml"),
            "--tags", ",".join(tags),
        ]
        if dry_run:
            cmd.extend(["-e", "dry_run=true"])

        try:
            subprocess.run(cmd, cwd=WORKSPACE_DIR)
        except Exception as e:
            print(f"❌ Error executing cleanup playbook: {e}")

        print("\n" + "=" * 75)
        input("Press [Enter] to return to dashboard...")
        
        # Refresh disk metrics
        self.disk_stats = get_disk_summary()
        self.storage_categories = get_category_sizes()
        self.stdscr.clear()
        curses.curs_set(0)

    def run_ansible_updates(self, selected_targets):
        """Execute update.yml playbook with selected upgrade targets."""
        curses.endwin()
        
        # Collect tags and extra vars
        all_tags = []
        include_system = False
        target_names = []

        for target in selected_targets:
            all_tags.extend(target.get("tags", []))
            target_names.append(target["name"])
            if target.get("id") == "system":
                include_system = True

        # Deduplicate tags
        tag_list = list(dict.fromkeys(all_tags))

        print("\n" + "=" * 75)
        print("🔄 EXECUTING SOFTWARE & PACKAGE UPGRADES")
        print(f"Targets: {', '.join(target_names)}")
        print(f"Tags   : {', '.join(tag_list)}")
        print("=" * 75 + "\n")

        cmd = [
            "ansible-playbook",
            os.path.join(PLAYBOOKS_DIR, "update.yml"),
            "--tags", ",".join(tag_list),
        ]
        if include_system:
            cmd.extend(["-e", "update_system_software=true"])

        try:
            subprocess.run(cmd, cwd=WORKSPACE_DIR)
        except Exception as e:
            print(f"❌ Error executing update playbook: {e}")

        print("\n" + "=" * 75)
        input("Press [Enter] to return to Upgrades dashboard...")
        self.stdscr.clear()
        curses.curs_set(0)

    def run_outdated_scan(self):
        """Execute quick scan for outdated packages."""
        curses.endwin()
        check_outdated_software()
        input("Press [Enter] to return to Upgrades dashboard...")
        self.stdscr.clear()
        curses.curs_set(0)

    def generate_and_open_report(self):
        """Generate HTML disk and large file report and open in browser."""
        curses.endwin()
        print("\n" + "=" * 75)
        print("📊 GENERATING DISK USAGE & LARGE FILE HTML REPORT")
        print("=" * 75 + "\n")

        script_path = os.path.join(SCRIPTS_DIR, "generate_html_report.py")
        try:
            subprocess.run([sys.executable, script_path], cwd=WORKSPACE_DIR)
            latest_report = os.path.expanduser("~/.local/share/mac-os-setup/reports/latest.html")
            if os.path.exists(latest_report):
                subprocess.run(["open", latest_report])
                print(f"\n🌐 Opened {latest_report} in your default browser!")
        except Exception as e:
            print(f"❌ Error generating report: {e}")

        input("\nPress [Enter] to return to dashboard...")
        self.stdscr.clear()
        curses.curs_set(0)

    def manage_schedule_menu(self):
        """Interactive schedule configuration, task toggles, and reload submenu."""
        curses.endwin()
        while True:
            cur_h, cur_m, clean_on, upd_on = get_current_schedule()
            loaded = is_launchagent_loaded()
            status_text = "🟢 Active (Loaded in launchd)" if loaded else "🔴 Disabled / Not Loaded"

            clean_status = "[ON]  (Runs disk reclamation & report)" if clean_on else "[OFF]"
            upd_status   = "[ON]  (Runs brew, mas, apps & dev tools)" if upd_on else "[OFF]"

            print("\n" + "=" * 75)
            print("⏰ macOS DAILY MAINTENANCE SCHEDULER CONFIGURATION")
            print("=" * 75)
            print(f"Current Daily Time : {format_schedule_time(cur_h, cur_m)}")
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
            print("  [B] Back to Main Menu")
            print("=" * 75)

            choice = input("Enter option [1-6, B]: ").strip().lower()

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

                cmd = [
                    "ansible-playbook",
                    os.path.join(PLAYBOOKS_DIR, "schedule.yml"),
                    "-e", f"schedule_daily_hour={new_h} schedule_daily_minute={new_m}"
                ]
                subprocess.run(cmd, cwd=WORKSPACE_DIR)
                print(f"\n✅ Schedule successfully updated and reloaded in launchd!")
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
                print(f"\n⚙️ Reloading LaunchAgent daemon...")
                cmd = ["ansible-playbook", os.path.join(PLAYBOOKS_DIR, "schedule.yml")]
                subprocess.run(cmd, cwd=WORKSPACE_DIR)
                print(f"\n✅ LaunchAgent successfully reloaded!")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "5":
                if os.path.exists(PLIST_PATH):
                    print("\n⚙️ Unloading LaunchAgent daemon...")
                    subprocess.run(["launchctl", "unload", PLIST_PATH])
                    print("🛑 LaunchAgent daemon unloaded and disabled.")
                else:
                    print("\n⚠️ No LaunchAgent plist found to unload.")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "6":
                log_file = os.path.expanduser("~/Library/Logs/mac-os-setup/daily-cleanup.log")
                if os.path.exists(log_file):
                    print(f"\n📜 Recent logs from {log_file}:")
                    print("-" * 75)
                    subprocess.run(["tail", "-n", "25", log_file])
                    print("-" * 75)
                else:
                    print(f"\nℹ️ No logs found yet at {log_file}.")
                input("\nPress [Enter] to continue...")

            elif choice in ["b", "q", ""]:
                break

        self.stdscr.clear()
        curses.curs_set(0)

    # ==========================================================================
    # Main Event Loop & Key Routing
    # ==========================================================================
    def main_loop(self):
        while True:
            # Render current active screen
            if self.current_screen == self.SCREEN_MAIN:
                self.draw_main_menu()
            elif self.current_screen == self.SCREEN_STORAGE:
                self.draw_storage_screen()
            elif self.current_screen == self.SCREEN_UPGRADES:
                self.draw_upgrade_screen()

            key = self.stdscr.getch()

            # Handle terminal resize
            if key == curses.KEY_RESIZE:
                self.stdscr.clear()
                continue

            # Route input by screen
            if self.current_screen == self.SCREEN_MAIN:
                self.handle_main_menu_key(key)
            elif self.current_screen == self.SCREEN_STORAGE:
                self.handle_storage_key(key)
            elif self.current_screen == self.SCREEN_UPGRADES:
                self.handle_upgrade_key(key)

    def handle_main_menu_key(self, key):
        if key in [curses.KEY_UP, ord('k')]:
            self.menu_cursor = max(0, self.menu_cursor - 1)
        elif key in [curses.KEY_DOWN, ord('j')]:
            self.menu_cursor = min(1, self.menu_cursor + 1)
        elif key in [ord('1')]:
            self.current_screen = self.SCREEN_UPGRADES
            self.status_msg = "Upgrades: [Space] Toggle, [U] Upgrade Selected, [S] Scan Outdated, [B] Back."
        elif key in [ord('2')]:
            self.current_screen = self.SCREEN_STORAGE
            self.status_msg = "Storage: [Space] Toggle, [C] Clean Selected, [D] Dry-Run, [B] Back."
        elif key in [10, 13]:  # Enter
            if self.menu_cursor == 0:
                self.current_screen = self.SCREEN_UPGRADES
                self.status_msg = "Upgrades: [Space] Toggle, [U] Upgrade Selected, [S] Scan Outdated, [B] Back."
            else:
                self.current_screen = self.SCREEN_STORAGE
                self.status_msg = "Storage: [Space] Toggle, [C] Clean Selected, [D] Dry-Run, [B] Back."
        elif key in [ord('s'), ord('S')]:
            self.manage_schedule_menu()
        elif key in [ord('r'), ord('R')]:
            self.generate_and_open_report()
        elif key in [ord('q'), ord('Q'), 27]:  # Q or ESC
            sys.exit(0)

    def handle_storage_key(self, key):
        if key in [curses.KEY_UP, ord('k')]:
            self.storage_cursor = max(0, self.storage_cursor - 1)
        elif key in [curses.KEY_DOWN, ord('j')]:
            self.storage_cursor = min(len(self.storage_categories) - 1, self.storage_cursor + 1)
        elif key == ord(' '):
            self.storage_categories[self.storage_cursor]["selected"] = not self.storage_categories[self.storage_cursor]["selected"]
        elif key in [ord('a'), ord('A')]:
            # Toggle all / none
            any_selected = any(c["selected"] for c in self.storage_categories)
            for c in self.storage_categories:
                c["selected"] = not any_selected
        elif key in [ord('c'), ord('C'), 10, 13]:  # C or Enter
            selected_tags = [c["tag"] for c in self.storage_categories if c["selected"]]
            if selected_tags:
                selected_tags.append("report")
                self.run_ansible_cleanup(selected_tags, dry_run=False)
                self.status_msg = "Storage cleanup completed successfully!"
            else:
                self.status_msg = "No categories selected. Use [Space] to select items."
        elif key in [ord('d'), ord('D')]:  # D for Dry-Run
            selected_tags = [c["tag"] for c in self.storage_categories if c["selected"]]
            if selected_tags:
                selected_tags.append("report")
                self.run_ansible_cleanup(selected_tags, dry_run=True)
                self.status_msg = "Dry-run preview completed."
            else:
                self.status_msg = "No categories selected for dry run."
        elif key in [ord('r'), ord('R')]:
            self.generate_and_open_report()
        elif key in [ord('b'), ord('B'), 27]:  # B or ESC -> Back to Main Menu
            self.current_screen = self.SCREEN_MAIN
            self.status_msg = "Use [↑/↓] or [1/2] to select, [Enter] to open module, [Q] to quit."
        elif key in [ord('q'), ord('Q')]:
            sys.exit(0)

    def handle_upgrade_key(self, key):
        if key in [curses.KEY_UP, ord('k')]:
            self.upgrade_cursor = max(0, self.upgrade_cursor - 1)
        elif key in [curses.KEY_DOWN, ord('j')]:
            self.upgrade_cursor = min(len(self.upgrade_targets) - 1, self.upgrade_cursor + 1)
        elif key == ord(' '):
            self.upgrade_targets[self.upgrade_cursor]["selected"] = not self.upgrade_targets[self.upgrade_cursor]["selected"]
        elif key in [ord('a'), ord('A')]:
            # Toggle all / none
            any_selected = any(t["selected"] for t in self.upgrade_targets)
            for t in self.upgrade_targets:
                t["selected"] = not any_selected
        elif key in [ord('u'), ord('U'), 10, 13]:  # U or Enter -> Upgrade selected
            selected = [t for t in self.upgrade_targets if t["selected"]]
            if selected:
                self.run_ansible_updates(selected)
                self.status_msg = "Software upgrades completed successfully!"
            else:
                self.status_msg = "No upgrade targets selected. Use [Space] to select items."
        elif key in [ord('s'), ord('S'), ord('o'), ord('O')]:  # S or O -> Scan Outdated
            self.run_outdated_scan()
            self.status_msg = "Scan for outdated software completed."
        elif key in [ord('b'), ord('B'), 27]:  # B or ESC -> Back to Main Menu
            self.current_screen = self.SCREEN_MAIN
            self.status_msg = "Use [↑/↓] or [1/2] to select, [Enter] to open module, [Q] to quit."
        elif key in [ord('q'), ord('Q')]:
            sys.exit(0)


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

