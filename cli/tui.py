#!/usr/bin/env python3
"""
Interactive Terminal User Interface (TUI) for macOS Cleanup, Maintenance & Scheduling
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
    """Read current schedule from group_vars/all.yml or fallback."""
    hour, minute = 9, 0
    if os.path.exists(VARS_FILE):
        try:
            with open(VARS_FILE, "r") as f:
                content = f.read()
            h_match = re.search(r"schedule_daily_hour:\s*(\d+)", content)
            m_match = re.search(r"schedule_daily_minute:\s*(\d+)", content)
            if h_match:
                hour = int(h_match.group(1))
            if m_match:
                minute = int(m_match.group(1))
        except Exception:
            pass
    return hour, minute

def update_schedule_in_vars(hour, minute):
    """Persist new schedule in group_vars/all.yml."""
    if not os.path.exists(VARS_FILE):
        return
    with open(VARS_FILE, "r") as f:
        content = f.read()
    
    content = re.sub(r"schedule_daily_hour:\s*\d+", f"schedule_daily_hour: {hour}", content)
    content = re.sub(r"schedule_daily_minute:\s*\d+", f"schedule_daily_minute: {minute}", content)
    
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

class MacCleanupTUI:
    def __init__(self, stdscr):
        self.stdscr = stdscr
        self.categories = get_category_sizes()
        self.cursor_idx = 0
        self.status_msg = "Use [↑/↓] to navigate, [Space] to toggle, [C] to Clean, [D] for Dry-Run, [S] for Schedule, [Q] to Quit."
        self.disk_stats = get_disk_summary()
        self.init_colors()

    def init_colors(self):
        curses.curs_set(0)
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_CYAN, -1)     # Header / accent
        curses.init_pair(2, curses.COLOR_GREEN, -1)    # Success / selected
        curses.init_pair(3, curses.COLOR_YELLOW, -1)   # Warning / hotkeys
        curses.init_pair(4, curses.COLOR_WHITE, curses.COLOR_BLUE) # Highlight bar
        curses.init_pair(5, curses.COLOR_RED, -1)      # Danger / used bar
        curses.init_pair(6, curses.COLOR_MAGENTA, -1)  # Special items

    def draw_dashboard(self):
        self.stdscr.clear()
        height, width = self.stdscr.getmaxyx()
        
        # 1. Header Banner
        header = " 🍎 macOS Ansible Setup, Maintenance & Disk Cleanup Suite "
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

        # 3. Section Title & Schedule Badge
        sched_h, sched_m = get_current_schedule()
        loaded = is_launchagent_loaded()
        sched_status = f"⏰ Active: {format_schedule_time(sched_h, sched_m)}" if loaded else "⏰ Inactive"
        sched_color = curses.color_pair(2) if loaded else curses.color_pair(5)
        
        self.stdscr.addstr(gauge_y + 3, 4, "── Reclaimable Categories & Clean Targets ─────── ", curses.color_pair(1))
        self.stdscr.addstr(gauge_y + 3, 54, f"[{sched_status}]", sched_color | curses.A_BOLD)

        # 4. Render Category Checklist
        start_y = gauge_y + 5
        for i, cat in enumerate(self.categories):
            y = start_y + i
            if y >= height - 7:
                break
            
            checkbox = "[✓]" if cat["selected"] else "[ ]"
            line = f" {checkbox} {cat['name']:<55} {cat['size_human']:>10} "
            
            if i == self.cursor_idx:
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
            ("[R] HTML Report", curses.color_pair(1)),
            ("[U] Update Brew", curses.color_pair(6)),
            ("[S] Change Schedule", curses.color_pair(3)),
            ("[Q] Quit", curses.color_pair(5)),
        ]
        
        hk_str = "  ".join([f"{name}" for name, _ in hotkeys])
        self.stdscr.addstr(actions_y + 1, 4, hk_str, curses.A_BOLD)

        # 6. Status Line
        self.stdscr.addstr(height - 2, 4, f"💡 {self.status_msg[:width-8]}", curses.color_pair(3))
        self.stdscr.refresh()

    def run_ansible_command(self, tags, dry_run=False):
        curses.endwin()
        print("\n" + "=" * 70)
        action_name = "DRY-RUN / PREVIEW" if dry_run else "EXECUTING CLEANUP"
        print(f"🚀 {action_name} for tags: {', '.join(tags)}")
        print("=" * 70 + "\n")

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
            print(f"Error executing playbook: {e}")

        print("\n" + "=" * 70)
        input("Press [Enter] to return to dashboard...")
        self.disk_stats = get_disk_summary()
        self.categories = get_category_sizes()
        self.stdscr.clear()

    def run_update_software(self):
        curses.endwin()
        print("\n" + "=" * 70)
        print("🔄 UPDATING SOFTWARE & HOMEBREW PACKAGES")
        print("=" * 70 + "\n")

        cmd = ["ansible-playbook", os.path.join(PLAYBOOKS_DIR, "update.yml")]
        try:
            subprocess.run(cmd, cwd=WORKSPACE_DIR)
        except Exception as e:
            print(f"Error running updates: {e}")

        input("\nPress [Enter] to return to dashboard...")
        self.stdscr.clear()

    def manage_schedule_menu(self):
        """Interactive schedule configuration and reload submenu."""
        curses.endwin()
        while True:
            cur_h, cur_m = get_current_schedule()
            loaded = is_launchagent_loaded()
            status_text = "🟢 Active (Loaded in launchd)" if loaded else "🔴 Disabled / Not Loaded"

            print("\n" + "=" * 70)
            print("⏰ macOS DAILY CLEANUP SCHEDULER CONFIGURATION")
            print("=" * 70)
            print(f"Current Daily Time : {format_schedule_time(cur_h, cur_m)}")
            print(f"Daemon Status      : {status_text}")
            print(f"LaunchAgent Plist  : {PLIST_PATH}")
            print("=" * 70)
            print("Options:")
            print("  [1] Change Daily Time & Reload Daemon")
            print("  [2] Reload / Restart Daemon with Current Time")
            print("  [3] Disable / Unload Daemon")
            print("  [4] View Daemon Logs (tail -n 20)")
            print("  [B] Back to Main Menu")
            print("=" * 70)

            choice = input("Enter option [1-4, B]: ").strip().lower()

            if choice == "1":
                time_str = input("\nEnter new daily time (e.g., '09:00', '14:30', '8:30 PM', '9am'): ").strip()
                parsed = parse_time_input(time_str)
                if not parsed:
                    print(f"❌ Invalid time format '{time_str}'. Please use HH:MM (e.g. 08:30 or 2:30 PM).")
                    input("\nPress [Enter] to continue...")
                    continue

                new_h, new_m = parsed
                update_schedule_in_vars(new_h, new_m)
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
                print(f"\n⚙️ Reloading LaunchAgent daemon...")
                cmd = ["ansible-playbook", os.path.join(PLAYBOOKS_DIR, "schedule.yml")]
                subprocess.run(cmd, cwd=WORKSPACE_DIR)
                print(f"\n✅ LaunchAgent successfully reloaded!")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "3":
                if os.path.exists(PLIST_PATH):
                    print("\n⚙️ Unloading LaunchAgent daemon...")
                    subprocess.run(["launchctl", "unload", PLIST_PATH])
                    print("🛑 LaunchAgent daemon unloaded and disabled.")
                else:
                    print("\n⚠️ No LaunchAgent plist found to unload.")
                input("\nPress [Enter] to continue...")
                break

            elif choice == "4":
                log_file = os.path.expanduser("~/Library/Logs/mac-os-setup/daily-cleanup.log")
                if os.path.exists(log_file):
                    print(f"\n📜 Recent logs from {log_file}:")
                    print("-" * 70)
                    subprocess.run(["tail", "-n", "25", log_file])
                    print("-" * 70)
                else:
                    print(f"\nℹ️ No logs found yet at {log_file}.")
                input("\nPress [Enter] to continue...")

            elif choice in ["b", "q", ""]:
                break

        self.stdscr.clear()

    def generate_and_open_report(self):
        curses.endwin()
        print("\n" + "=" * 70)
        print("📊 GENERATING DISK USAGE & LARGE FILE HTML REPORT")
        print("=" * 70 + "\n")

        script_path = os.path.join(SCRIPTS_DIR, "generate_html_report.py")
        try:
            subprocess.run([sys.executable, script_path], cwd=WORKSPACE_DIR)
            latest_report = os.path.expanduser("~/.mac-os-setup/reports/latest.html")
            if os.path.exists(latest_report):
                subprocess.run(["open", latest_report])
                print(f"\n🌐 Opened {latest_report} in your default browser!")
        except Exception as e:
            print(f"Error generating report: {e}")

        input("\nPress [Enter] to return to dashboard...")
        self.stdscr.clear()

    def main_loop(self):
        while True:
            self.draw_dashboard()
            key = self.stdscr.getch()

            if key in [curses.KEY_UP, ord('k')]:
                self.cursor_idx = max(0, self.cursor_idx - 1)
            elif key in [curses.KEY_DOWN, ord('j')]:
                self.cursor_idx = min(len(self.categories) - 1, self.cursor_idx + 1)
            elif key == ord(' '):
                self.categories[self.cursor_idx]["selected"] = not self.categories[self.cursor_idx]["selected"]
            elif key in [ord('c'), ord('C'), 10, 13]: # C or Enter
                selected_tags = [c["tag"] for c in self.categories if c["selected"]]
                if selected_tags:
                    selected_tags.append("report")
                    self.run_ansible_command(selected_tags, dry_run=False)
                    self.status_msg = "Cleanup completed successfully!"
                else:
                    self.status_msg = "No categories selected. Use [Space] to select items."
            elif key in [ord('d'), ord('D')]: # D for Dry-Run
                selected_tags = [c["tag"] for c in self.categories if c["selected"]]
                if selected_tags:
                    selected_tags.append("report")
                    self.run_ansible_command(selected_tags, dry_run=True)
                    self.status_msg = "Dry-run preview completed."
                else:
                    self.status_msg = "No categories selected for dry run."
            elif key in [ord('r'), ord('R')]:
                self.generate_and_open_report()
            elif key in [ord('u'), ord('U')]:
                self.run_update_software()
            elif key in [ord('s'), ord('S')]:
                self.manage_schedule_menu()
            elif key in [ord('q'), ord('Q'), 27]: # Q or ESC
                break

def main():
    try:
        curses.wrapper(lambda stdscr: MacCleanupTUI(stdscr).main_loop())
    except KeyboardInterrupt:
        pass
    print("\n👋 macOS Cleanup Suite exited.\n")

if __name__ == "__main__":
    main()
