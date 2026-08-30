#!/usr/bin/env python3
"""
Interactive Terminal User Interface (TUI) for macOS Cleanup and Maintenance
"""

import os
import sys
import subprocess
import curses
import shutil
from disk_scanner import get_disk_summary, get_category_sizes, format_bytes

WORKSPACE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYBOOKS_DIR = os.path.join(WORKSPACE_DIR, "playbooks")
SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")

class MacCleanupTUI:
    def __init__(self, stdscr):
        self.stdscr = stdscr
        self.categories = get_category_sizes()
        self.cursor_idx = 0
        self.status_msg = "Use [↑/↓] to navigate, [Space] to toggle, [C] to Clean, [D] for Dry-Run, [R] for Report, [Q] to Quit."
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

        # 3. Section Title
        self.stdscr.addstr(gauge_y + 3, 4, "── Reclaimable Categories & Clean Targets ────────────────────────", curses.color_pair(1))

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
            ("[S] Daily Schedule", curses.color_pair(3)),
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

    def run_schedule_agent(self):
        curses.endwin()
        print("\n" + "=" * 70)
        print("⏰ CONFIGURING DAILY LAUNCHAGENT SCHEDULER")
        print("=" * 70 + "\n")

        cmd = ["ansible-playbook", os.path.join(PLAYBOOKS_DIR, "schedule.yml")]
        try:
            subprocess.run(cmd, cwd=WORKSPACE_DIR)
        except Exception as e:
            print(f"Error setting schedule: {e}")

        input("\nPress [Enter] to return to dashboard...")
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
                self.run_schedule_agent()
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
