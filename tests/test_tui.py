#!/usr/bin/env python3
"""
Unit tests for cli/tui.py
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

import cli.tui as tui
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
                # Test reading
                hour, minute, clean_on, upd_on = get_current_schedule()
                self.assertEqual(hour, 8)
                self.assertEqual(minute, 15)
                self.assertTrue(clean_on)
                self.assertFalse(upd_on)

                # Test updating
                update_schedule_in_vars(hour=14, minute=45, cleanup_enabled=False, updates_enabled=True)

                h2, m2, c2, u2 = get_current_schedule()
                self.assertEqual(h2, 14)
                self.assertEqual(m2, 45)
                self.assertFalse(c2)
                self.assertTrue(u2)

                # Check file contents preserve other vars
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
    """Tests for TUI state machine and key handlers."""

    def setUp(self):
        self.mock_stdscr = MagicMock()
        with patch("cli.tui.get_disk_summary", return_value={"total": "1 TB", "used": "500 GB", "free": "500 GB", "percent_used": 50.0, "total_bytes": 10**12, "used_bytes": 5*10**11, "free_bytes": 5*10**11}), \
             patch("cli.tui.get_category_sizes", return_value=[{"id": "c1", "tag": "c1", "name": "Cat 1", "size_human": "1 GB", "size_bytes": 10**9, "selected": True, "safe": True}]):
            self.tui_app = MacSuiteTUI(self.mock_stdscr)

    def test_main_menu_navigation(self):
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)
        self.assertEqual(self.tui_app.menu_cursor, 0)

        # Move down
        self.tui_app.handle_main_menu_key(ord('j'))
        self.assertEqual(self.tui_app.menu_cursor, 1)

        # Move up
        self.tui_app.handle_main_menu_key(ord('k'))
        self.assertEqual(self.tui_app.menu_cursor, 0)

        # Press '1' -> Upgrades screen
        self.tui_app.handle_main_menu_key(ord('1'))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_UPGRADES)

        # Press 'B' -> Main screen
        self.tui_app.handle_upgrade_key(ord('b'))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_MAIN)

        # Press '2' -> Storage screen
        self.tui_app.handle_main_menu_key(ord('2'))
        self.assertEqual(self.tui_app.current_screen, MacSuiteTUI.SCREEN_STORAGE)

    def test_storage_toggle_keys(self):
        self.tui_app.current_screen = MacSuiteTUI.SCREEN_STORAGE
        initial_state = self.tui_app.storage_categories[0]["selected"]

        # Space toggles
        self.tui_app.handle_storage_key(ord(' '))
        self.assertEqual(self.tui_app.storage_categories[0]["selected"], not initial_state)

        # 'A' toggles all
        self.tui_app.handle_storage_key(ord('a'))
        # Should now be True (all selected)
        self.assertTrue(all(c["selected"] for c in self.tui_app.storage_categories))


if __name__ == "__main__":
    unittest.main()
