#!/usr/bin/env python3
"""
Unit tests for cli/tui.py (TUI helpers, navigation, and 100% CLI feature parity)
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from cli.tui import (
    parse_time_input,
    format_schedule_time,
    get_current_schedule,
    update_schedule_in_vars,
    is_launchagent_loaded,
    get_default_upgrade_targets,
    MacSuiteTUI,
)


class TestTUIUtils(unittest.TestCase):
    """Tests for TUI helper and parsing logic."""

    def test_parse_time_input_24h(self):
        self.assertEqual(parse_time_input("09:30"), (9, 30))
        self.assertEqual(parse_time_input("14:00"), (14, 0))
        self.assertEqual(parse_time_input("00:00"), (0, 0))
        self.assertEqual(parse_time_input("23:59"), (23, 59))
        self.assertEqual(parse_time_input("8:05"), (8, 5))

    def test_parse_time_input_12h_am_pm(self):
        self.assertEqual(parse_time_input("9am"), (9, 0))
        self.assertEqual(parse_time_input("9:30 AM"), (9, 30))
        self.assertEqual(parse_time_input("9pm"), (21, 0))
        self.assertEqual(parse_time_input("9:30 PM"), (21, 30))
        self.assertEqual(parse_time_input("12am"), (0, 0))
        self.assertEqual(parse_time_input("12:00 AM"), (0, 0))
        self.assertEqual(parse_time_input("12pm"), (12, 0))
        self.assertEqual(parse_time_input("12:30 PM"), (12, 30))

    def test_parse_time_input_integer_hour(self):
        self.assertEqual(parse_time_input("9"), (9, 0))
        self.assertEqual(parse_time_input("14"), (14, 0))
        self.assertEqual(parse_time_input("0"), (0, 0))

    def test_parse_time_input_invalid(self):
        self.assertIsNone(parse_time_input("25:00"))
        self.assertIsNone(parse_time_input("12:60"))
        self.assertIsNone(parse_time_input("-1:00"))
        self.assertIsNone(parse_time_input("hello"))
        self.assertIsNone(parse_time_input(""))
        self.assertIsNone(parse_time_input("12:34:56"))

    def test_format_schedule_time(self):
        self.assertEqual(format_schedule_time(9, 0), "9:00 AM (09:00)")
        self.assertEqual(format_schedule_time(9, 30), "9:30 AM (09:30)")
        self.assertEqual(format_schedule_time(0, 0), "12:00 AM (00:00)")
        self.assertEqual(format_schedule_time(12, 0), "12:00 PM (12:00)")
        self.assertEqual(format_schedule_time(14, 30), "2:30 PM (14:30)")
        self.assertEqual(format_schedule_time(23, 59), "11:59 PM (23:59)")

    def test_get_default_upgrade_targets(self):
        targets = get_default_upgrade_targets()
        self.assertIsInstance(targets, list)
        self.assertGreaterEqual(len(targets), 6)

        target_ids = [t["id"] for t in targets]
        self.assertIn("brew", target_ids)
        self.assertIn("mas", target_ids)
        self.assertIn("msupdate", target_ids)
        self.assertIn("pipx", target_ids)
        self.assertIn("uv", target_ids)

        for t in targets:
            self.assertIn("id", t)
            self.assertIn("name", t)
            self.assertIn("desc", t)
            self.assertIn("tags", t)
            self.assertIn("selected", t)
            self.assertIsInstance(t["tags"], list)

    @patch("subprocess.run")
    def test_is_launchagent_loaded(self, mock_run):
        mock_run.return_value = MagicMock(stdout="12345 0 io.bushel.maintenance\n67890 0 com.apple.Finder")
        self.assertTrue(is_launchagent_loaded())

        mock_run.return_value = MagicMock(stdout="67890 0 com.apple.Finder")
        self.assertFalse(is_launchagent_loaded())

        mock_run.side_effect = Exception("error")
        self.assertFalse(is_launchagent_loaded())

    def test_schedule_vars_read_write(self):
        sample_yaml = """---
schedule_daily_hour: 8
schedule_daily_minute: 15
schedule_include_cleanup: true
schedule_include_updates: false
other_var: 123
"""
        with tempfile.NamedTemporaryFile("w+", delete=False) as tf:
            tf.write(sample_yaml)
            temp_path = tf.name

        try:
            with patch("cli.tui.VARS_FILE", temp_path):
                hour, minute, clean_on, upd_on = get_current_schedule()
                self.assertEqual(hour, 8)
                self.assertEqual(minute, 15)
                self.assertTrue(clean_on)
                self.assertFalse(upd_on)

                update_schedule_in_vars(hour=14, minute=45, cleanup_enabled=False, updates_enabled=True)

                h2, m2, c2, u2 = get_current_schedule()
                self.assertEqual(h2, 14)
                self.assertEqual(m2, 45)
                self.assertFalse(c2)
                self.assertTrue(u2)

                with open(temp_path, "r") as f:
                    content = f.read()
                self.assertIn("schedule_daily_hour: 14", content)
                self.assertIn("schedule_daily_minute: 45", content)
                self.assertIn("schedule_include_cleanup: false", content)
                self.assertIn("schedule_include_updates: true", content)
                self.assertIn("other_var: 123", content)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)


class TestTUINavigation(unittest.TestCase):
    """Tests for TUI state machine, screens, key handlers, and CLI feature parity."""

    def setUp(self):
        self.mock_stdscr = MagicMock()
        self.mock_stdscr.getmaxyx.return_value = (40, 120)
        self.sample_catalog = {
            "core": [
                {
                    "id": "homebrew",
                    "name": "Homebrew Package Manager",
                    "category": "Core Foundation",
                    "tags": ["brew", "core"],
                    "installed": True,
                },
                {
                    "id": "oh-my-zsh",
                    "name": "Oh My Zsh Framework",
                    "category": "Shell & Prompt",
                    "tags": ["shell", "zsh"],
                    "installed": True,
                },
            ],
            "core_installed_count": 2,
            "core_total_count": 2,
            "optional": [
                {
                    "id": "iterm2",
                    "name": "iTerm2",
                    "category": "Terminals",
                    "description": "Terminal replacement",
                    "installed": False,
                    "enabled": True,
                },
                {
                    "id": "kitty",
                    "name": "kitty",
                    "category": "Terminals",
                    "description": "GPU terminal",
                    "installed": False,
                    "enabled": False,
                },
            ],
            "optional_installed_count": 0,
            "optional_enabled_count": 1,
            "optional_total_count": 2,
            "vscode_extensions": [{"id": "ms-python.python", "installed": True}],
        }
        self.sample_channel = {
            "active_channel": "stable",
            "target_tag": "v1.0.0",
            "channel_description": "Stable release channel",
            "manifest_url": "https://andyg-0.github.io/bushel/channels.json",
            "manifest_source": "local_fallback",
            "auto_pull": True,
            "rerun_playbook": True,
            "environment": "local",
            "workspace_dir": REPO_ROOT,
            "available_channels": {
                "stable": {"tag": "v1.0.0", "description": "Stable"},
                "test": {"tag": "v1.1.0-rc.1", "description": "Test"},
                "edge": {"tag": "v1.1.0-edge", "description": "Edge"},
            },
            "git": {"branch": "main", "commit": "abc1234", "tag": "v1.0.0", "dirty": False},
        }
        with patch(
            "cli.tui.get_disk_summary",
            return_value={
                "total": "1 TB",
                "used": "500 GB",
                "free": "500 GB",
                "percent_used": 50.0,
                "total_bytes": 10**12,
                "used_bytes": 5 * 10**11,
                "free_bytes": 5 * 10**11,
            },
        ), patch(
            "cli.tui.get_category_sizes",
            return_value=[
                {
                    "id": "c1",
                    "tag": "c1",
                    "name": "Cat 1",
                    "size_human": "1 GB",
                    "size_bytes": 10**9,
                    "selected": True,
                    "safe": True,
                }
            ],
        ):
            self.tui_app = MacSuiteTUI(self.mock_stdscr)

    def test_main_menu_navigation_all_modules(self):
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)
        self.assertEqual(self.tui_app.menu_cursor, 0)

        # Move down and up
        self.tui_app.handle_main_menu_key(ord("j"))
        self.assertEqual(self.tui_app.menu_cursor, 1)
        self.tui_app.handle_main_menu_key(ord("k"))
        self.assertEqual(self.tui_app.menu_cursor, 0)

        # Press '1' -> Upgrades screen -> 'b' back
        self.tui_app.handle_main_menu_key(ord("1"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_UPGRADES)
        self.tui_app.handle_upgrade_key(ord("b"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

        # Press '2' -> Storage screen -> 'b' back
        self.tui_app.handle_main_menu_key(ord("2"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_STORAGE)
        self.tui_app.handle_storage_key(ord("b"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

        # Press '3' -> Blueprint screen -> 'b' back
        with patch("cli.tui.get_full_catalog_summary", return_value=self.sample_catalog):
            self.tui_app.handle_main_menu_key(ord("3"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_BLUEPRINT)
            self.tui_app.handle_blueprint_key(ord("b"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

            # Press '4' -> Optional Catalog screen -> 'b' back
            self.tui_app.handle_main_menu_key(ord("4"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_OPTIONAL)
            self.tui_app.handle_optional_key(ord("b"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

        # Press '5' -> Channels & Automation screen -> 'b' back
        with patch("cli.tui.get_channel_status", return_value=self.sample_channel):
            self.tui_app.handle_main_menu_key(ord("5"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_CHANNELS)
            self.tui_app.handle_channels_key(ord("b"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

        # Press '6' -> Logs & Run History screen -> 'b' back
        self.tui_app.handle_main_menu_key(ord("6"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_LOGS)
        self.tui_app.handle_logs_key(ord("b"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)


    def test_overview_screen_keys_and_draw(self):
        sample_status = {
            "last_run": {"status": "success", "success": True, "playbook": "site.yml", "duration_seconds": 3},
            "channel": {"active_channel": "stable", "target_tag": "v1.0.0", "git": {"commit": "abc123"}},
            "brew_autoupdate": {"enabled": True, "greedy_casks": False, "interval_seconds": 86400},
            "schedule": {"formatted_time": "9:00 AM (09:00)", "daemon_loaded": False, "auto_pull": True,
                         "rerun_playbook": True, "include_cleanup": True, "include_updates": False},
            "catalog_summary": {"core_installed": 3, "core_total": 5, "optional_installed": 1,
                                "optional_enabled": 2, "optional_total": 10},
            "disk": {"total": "500 GB", "used": "250 GB", "free": "250 GB", "percent_used": 50.0},
        }
        with patch("cli.tui.gather_full_status", return_value=sample_status) as mock_status:
            self.tui_app.handle_main_menu_key(ord("0"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_OVERVIEW)
            self.tui_app.draw_overview_screen()
            self.assertEqual(self.tui_app.overview_status, sample_status)

            calls_before = mock_status.call_count
            self.tui_app.handle_overview_key(ord("r"))
            self.assertEqual(mock_status.call_count, calls_before + 1)

            # Number keys jump straight to other screens, B returns to the main menu
            self.tui_app.handle_overview_key(ord("6"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_LOGS)
            self.tui_app._open_screen(MacSuiteTUI.SCREEN_OVERVIEW)
            self.tui_app.handle_overview_key(ord("b"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

            self.tui_app.handle_main_menu_key(ord("o"))
            self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_OVERVIEW)

    def test_storage_toggle_keys(self):
        self.tui_app.current_screen = MacSuiteTUI.SCREEN_STORAGE
        initial_state = self.tui_app.storage_categories[0]["selected"]

        # Space toggles
        self.tui_app.handle_storage_key(ord(" "))
        self.assertEqual(self.tui_app.storage_categories[0]["selected"], not initial_state)

        # 'A' toggles all
        self.tui_app.handle_storage_key(ord("a"))
        self.assertTrue(all(c["selected"] for c in self.tui_app.storage_categories))

    @patch("builtins.input", return_value="")
    @patch("curses.endwin")
    @patch("cli.tui.execute_playbook")
    def test_blueprint_setup_and_presets(self, mock_exec, _mock_endwin, _mock_input):
        mock_exec.return_value = {"run_id": "r1", "success": True, "status": "success"}
        with patch("cli.tui.get_full_catalog_summary", return_value=self.sample_catalog):
            self.tui_app._open_screen(MacSuiteTUI.SCREEN_BLUEPRINT)

            # Toggle first item off with Space
            self.assertTrue(self.tui_app.blueprint_selections["homebrew"])
            self.tui_app.handle_blueprint_key(ord(" "))
            self.assertFalse(self.tui_app.blueprint_selections["homebrew"])

            # Dry-run selected (only oh-my-zsh selected -> tags=['shell', 'zsh'])
            self.tui_app.handle_blueprint_key(ord("d"))
            mock_exec.assert_called_with(
                "setup.yml",
                tags=["shell", "zsh"],
                extra_vars=None,
                dry_run=True,
                stream_output=True,
                channel=unittest.mock.ANY,
            )

            # Role preset '3' -> --languages
            self.tui_app.handle_blueprint_key(ord("3"))
            mock_exec.assert_called_with(
                "setup.yml",
                tags=["languages"],
                extra_vars=None,
                dry_run=False,
                stream_output=True,
                channel=unittest.mock.ANY,
            )

    @patch("builtins.input", return_value="")
    @patch("curses.endwin")
    @patch("cli.tui.execute_playbook")
    @patch("cli.tui.set_optional_package_enabled")
    def test_optional_catalog_toggle_and_install(self, mock_set_opt, mock_exec, _mock_endwin, _mock_input):
        mock_exec.return_value = {"run_id": "r2", "success": True, "status": "success"}
        with patch("cli.tui.get_full_catalog_summary", return_value=self.sample_catalog):
            self.tui_app._open_screen(MacSuiteTUI.SCREEN_OPTIONAL)

            # Space toggles 'iterm2' (currently enabled=True -> False)
            self.tui_app.handle_optional_key(ord(" "))
            mock_set_opt.assert_called_once_with("iterm2", enabled=False)

            # 'D' runs dry-run install of optional packages
            self.tui_app.handle_optional_key(ord("d"))
            mock_exec.assert_called_once_with(
                "setup.yml",
                tags=["optional"],
                extra_vars=None,
                dry_run=True,
                stream_output=True,
                channel=unittest.mock.ANY,
            )

    @patch("cli.tui.update_brew_autoupdate_settings")
    @patch("cli.tui.update_channel_settings")
    def test_channels_and_brew_autoupdate_keys(self, mock_upd_chan, mock_upd_brew):
        mock_upd_brew.return_value = {
            "enabled": False,
            "interval_seconds": 86400,
            "greedy_casks": False,
            "cleanup_prune_all": True,
            "brew_installed": True,
            "native_autoupdate_running": False,
        }
        with patch("cli.tui.get_channel_status", return_value=self.sample_channel):
            self.tui_app._open_screen(MacSuiteTUI.SCREEN_CHANNELS)

            # '3' switches channel to edge
            self.tui_app.handle_channels_key(ord("3"))
            mock_upd_chan.assert_called_with(channel="edge")

            # 'W' toggles brew auto-update enabled
            self.tui_app.handle_channels_key(ord("w"))
            mock_upd_brew.assert_called_once()

            # 'A' toggles scheduled GitHub auto-pull
            self.tui_app.handle_channels_key(ord("a"))
            mock_upd_chan.assert_called_with(auto_pull=False)

    @patch("builtins.input", return_value="")
    @patch("curses.endwin")
    @patch("cli.tui.sync_channel")
    @patch("cli.tui.execute_playbook")
    def test_logs_and_manual_run_keys(self, mock_exec, mock_sync, _mock_endwin, _mock_input):
        mock_exec.return_value = {"run_id": "r3", "success": True, "status": "success"}
        mock_sync.return_value = {"channel": "stable", "target_tag": "v1.0.0", "steps": ["synced"]}
        self.tui_app._open_screen(MacSuiteTUI.SCREEN_LOGS)

        # 'D' dry-runs site.yml
        self.tui_app.handle_logs_key(ord("d"))
        mock_exec.assert_called_with(
            "site.yml",
            tags=None,
            extra_vars=None,
            dry_run=True,
            stream_output=True,
            channel=unittest.mock.ANY,
        )

        # 'P' pulls channel first and runs site.yml
        self.tui_app.handle_logs_key(ord("p"))
        mock_sync.assert_called_once_with(rerun_playbook=False, dry_run=False)

    def test_draw_all_screens_without_error(self):
        with patch("cli.tui.get_full_catalog_summary", return_value=self.sample_catalog), patch(
            "cli.tui.get_channel_status", return_value=self.sample_channel
        ):
            self.tui_app.draw_main_menu()
            self.tui_app.draw_storage_screen()
            self.tui_app.draw_upgrade_screen()
            self.tui_app.draw_blueprint_screen()
            self.tui_app.draw_optional_screen()
            self.tui_app.draw_channels_screen()
            self.tui_app.draw_logs_screen()


class FakeScreen:
    """Records what is drawn, by terminal column."""

    def __init__(self, rows, cols):
        self.size = (rows, cols)
        self.keys = []
        self.clear()

    def clear(self):
        self.lines = [""] * self.size[0]

    def getmaxyx(self):
        return self.size

    def addstr(self, y, x, text, attr=0):
        from cli.tui import display_width

        line = self.lines[y]
        self.lines[y] = line + " " * (x - display_width(line)) + text

    def getch(self):
        return self.keys.pop(0)

    def refresh(self):
        pass


class TestTUILayout(unittest.TestCase):
    """Every screen at two sizes: all keys visible, nothing wider than the window."""

    def test_no_key_is_cut_off_at_any_size(self):
        from cli import tui

        self.maxDiff = None
        TestTUINavigation.setUp(self)
        app = self.tui_app
        app.backup_data = None
        draws = {"MAIN_MENU": app.draw_main_menu, "STORAGE": app.draw_storage_screen, "UPGRADES": app.draw_upgrade_screen,
                 "BLUEPRINT": app.draw_blueprint_screen, "OPTIONAL": app.draw_optional_screen,
                 "CHANNELS": app.draw_channels_screen, "LOGS": app.draw_logs_screen, "BACKUP": app.draw_backup_screen,
                 "OVERVIEW": app.draw_overview_screen}
        self.assertEqual(set(draws), set(tui.SCREEN_KEYS))
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ, {
                "HOME": t, "BUSHEL_CONFIG_DIR": os.path.join(t, "c"), "BUSHEL_STATE_DIR": os.path.join(t, "s")}), \
                patch("cli.tui.get_full_catalog_summary", return_value=self.sample_catalog), \
                patch("cli.tui.get_channel_status", return_value=self.sample_channel):
            for size in ((24, 80), (40, 120)):
                app.stdscr = scr = FakeScreen(*size)
                for name, draw in draws.items():
                    with self.subTest(screen=name, size=size):
                        app.current_screen = name
                        app.status_msg = tui.SCREEN_TIPS[name]
                        draw()
                        text = "\n".join(scr.lines)
                        for key, short, _ in tui.SCREEN_KEYS[name]:
                            self.assertIn(f"[{key}] {short}", text)
                        self.assertIn("[?] Help", text)
                        self.assertIn(tui.SCREEN_TIPS[name], text)
                        for line in scr.lines:
                            self.assertLess(tui.display_width(line), size[1], line)

    def test_help_lists_every_key(self):
        from cli import tui

        TestTUINavigation.setUp(self)
        app = self.tui_app
        app.stdscr = scr = FakeScreen(40, 120)
        app.current_screen = app.SCREEN_BACKUP
        scr.keys = [ord("z")]
        app.show_help()
        for key, short, text in tui.SCREEN_KEYS["BACKUP"]:
            self.assertIn(text, "\n".join(scr.lines))

    def test_documented_backup_keys_have_a_handler(self):
        import inspect
        from cli import tui

        src = inspect.getsource(tui.MacSuiteTUI.handle_backup_key)
        for key, _, _ in tui.SCREEN_KEYS["BACKUP"]:
            k = {"Space": " "}.get(key, key)
            self.assertTrue(f'"{k.lower()}":' in src or f'ord("{k.lower()}")' in src, key)

    def test_width(self):
        from cli.tui import clip, display_width, pad

        self.assertEqual(display_width("💾 a"), 4)
        self.assertEqual(display_width(clip("💾💾💾💾", 5)), 5)
        self.assertEqual(display_width(pad("💾", 6)), 6)


class TestTUIBackupScreen(unittest.TestCase):
    """Screen [7] Backup & Restore, sandboxed in a temp HOME/config/state."""

    def setUp(self):
        import shutil

        self._rm = shutil.rmtree
        self.tmp = tempfile.mkdtemp(prefix="bushel-tui-test-")
        self.home = os.path.join(self.tmp, "home")
        self.dest = os.path.join(self.tmp, "dest")
        os.makedirs(self.home)
        with open(os.path.join(self.home, ".zshrc"), "w") as f:
            f.write("export A=1\n")
        self.env = patch.dict(os.environ, {"HOME": self.home, "BUSHEL_CONFIG_DIR": os.path.join(self.tmp, "cfg"),
                                           "BUSHEL_STATE_DIR": os.path.join(self.tmp, "state")})
        self.env.start()
        TestTUINavigation.setUp(self)  # same mocked curses app, without re-running its tests
        import cli.tui as tui_mod

        self.tui_mod = tui_mod
        self.bc = tui_mod.bc

    def tearDown(self):
        self.env.stop()
        self._rm(self.tmp, ignore_errors=True)

    def _keys(self, *answers):
        return patch("builtins.input", side_effect=list(answers))

    def test_open_draw_toggle_and_back(self):
        self.tui_app.handle_main_menu_key(ord("7"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_BACKUP)
        self.tui_app.draw_backup_screen()
        first = self.tui_app.backup_data["categories"][0]
        self.tui_app.handle_backup_key(ord(" "))
        self.assertEqual(self.bc.load_config()["categories"][first["id"]], not first["enabled"])
        self.tui_app.handle_backup_key(self.tui_mod.curses.KEY_DOWN)
        self.assertEqual(self.tui_app.backup_cursor, 1)
        self.tui_app.handle_backup_key(ord("b"))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

    def test_add_destination_schedule_workspaces_and_run(self):
        self.tui_app._open_screen(MacSuiteTUI.SCREEN_BACKUP)
        # add: type, name, target, profile, keep, then [Enter] to return
        with self._keys("folder", "local", self.dest, "full", "7", ""):
            self.tui_app.handle_backup_key(ord("+"))
        d = self.bc.get_destination(self.bc.load_config(), "local")
        self.assertEqual((d["path"], d["keep_changed_days"]), (self.dest, 7))

        # schedule: weekly 3:15am friday, catch-up off, AC off, low priority, enabled, don't install, [Enter]
        with self._keys("weekly", "3:15am", "fri", "n", "n", "low", "y", "n", ""):
            self.tui_app.handle_backup_key(ord("s"))
        sch = self.bc.load_config()["schedule"]
        self.assertEqual((sch["frequency"], sch["hour"], sch["minute"], sch["weekday"], sch["catch_up"],
                          sch["priority"]), ("weekly", 3, 15, 5, False, "low"))

        # invalid time is reported, not raised
        with self._keys("daily", "99:99", "", "", "", "", ""):
            self.tui_app.handle_backup_key(ord("s"))
        self.assertIn("Invalid time", self.tui_app.status_msg)

        with self._keys("~/code", "n", ".noback", ""):
            self.tui_app.handle_backup_key(ord("w"))
        ws = self.bc.load_config()["workspaces"]
        self.assertEqual((ws["roots"], ws["respect_gitignore"], ws["ignore_file"]), (["~/code"], False, ".noback"))

        cfg = self.bc.load_config()
        cfg["categories"] = {c: c == "dotfiles" for c in self.bc.CATEGORY_IDS}
        self.bc.save_config(cfg)
        with self._keys(""):
            self.tui_app.handle_backup_key(ord("n"))
        self.assertIn("OK", self.tui_app.status_msg)
        machine = os.listdir(self.dest)[0]
        self.assertTrue(os.path.isfile(os.path.join(self.dest, machine, "current", "dotfiles", ".zshrc")))

        with self._keys("n", ""):
            self.tui_app.handle_backup_key(ord("v"))
        self.assertIn("in sync", self.tui_app.status_msg)

        # restore plan: source, machine, categories, dry-run yes, install no, [Enter]
        with self._keys("local", "", "", "y", "n", ""):
            self.tui_app.handle_backup_key(ord("o"))
        self.assertIn("Restore plan finished: OK", self.tui_app.status_msg)

        # overview card reflects the backup
        with patch.object(self.tui_mod.bs, "is_loaded", return_value=True):
            st = self.tui_app.ensure_overview_loaded(force=True)
        value, sub, _ = self.tui_app._backup_kpi(st["backup"])
        self.assertIn("local", sub)

    def test_setup_wizard_key_u(self):
        self.tui_app._open_screen(MacSuiteTUI.SCREEN_BACKUP)
        with patch.object(self.tui_mod.bs, "is_loaded", return_value=False):
            self.tui_app.draw_backup_screen()
            self.assertFalse(self.tui_app.backup_data["setup"]["complete"])
            _, sub, _ = self.tui_app._backup_kpi(self.tui_mod.actions.backup_summary())
            self.assertIn("[U]", sub)
        answers = [
            "", "folder", self.dest, "", "", "", "",   # add dest (default name/profile), test it, no more
            "n", "n", "y", "n", "n", "n", "n", "n", "n",  # pick categories: dotfiles only (secrets off)
            "", "9pm", "",                             # schedule: daily 21:00, catch-up on
            "", "",                                    # no audit, first backup: full
            "",                                        # [Enter] back to the screen
        ]
        with self._keys(*answers), patch.object(self.tui_mod.bs, "is_loaded", return_value=True):
            self.tui_app.handle_backup_key(ord("u"))
        self.assertEqual(self.tui_app.status_msg, "Backup setup complete.")
        cfg = self.bc.load_config()
        self.assertEqual([d["name"] for d in cfg["destinations"]], ["local"])
        self.assertEqual((cfg["schedule"]["hour"], cfg["categories"]["secrets"]), (21, False))
        machine = os.listdir(self.dest)[0]
        self.assertTrue(os.path.isfile(os.path.join(self.dest, machine, "current", "dotfiles", ".zshrc")))


if __name__ == "__main__":
    unittest.main()
