#!/usr/bin/env python3
"""
Unit tests for cli/actions.py and cli/schedule_manager.py (shared TUI/GUI/CLI action layer)
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from cli import actions
from cli import schedule_manager as sm
import cli.state_manager as state


class TestUpgradeResolution(unittest.TestCase):
    def test_resolve_upgrade_multiple_targets(self):
        tags, extra = actions.resolve_upgrade(["brew", "mas"])
        self.assertEqual(tags, ["brew", "casks", "mas"])
        self.assertIsNone(extra)

    def test_resolve_upgrade_system_sets_extra_vars(self):
        tags, extra = actions.resolve_upgrade(["system"])
        self.assertEqual(tags, ["system"])
        self.assertEqual(extra, {"update_system_software": "true"})

    def test_resolve_upgrade_empty_means_everything(self):
        self.assertEqual(actions.resolve_upgrade([]), (None, None))

    def test_expand_aliases_and_all(self):
        self.assertEqual(actions.expand_upgrade_targets(["all"]), [])
        expanded = actions.expand_upgrade_targets(["devtools", "brew"])
        self.assertEqual(expanded, ["pipx", "uv", "node", "gh", "brew"])
        self.assertEqual(actions.expand_upgrade_targets(["apps"]), ["msupdate"])

    def test_expand_unknown_target_raises(self):
        with self.assertRaises(ValueError):
            actions.expand_upgrade_targets(["bogus"])

    def test_upgrade_targets_are_copies(self):
        targets = actions.get_upgrade_targets()
        targets[0]["selected"] = "mutated"
        self.assertNotEqual(actions.get_upgrade_targets()[0]["selected"], "mutated")
        system = [t for t in actions.get_upgrade_targets() if t["id"] == "system"][0]
        self.assertFalse(system["selected"])


class TestBlueprintAndCatalog(unittest.TestCase):
    def test_resolve_blueprint_tags(self):
        tags = actions.resolve_blueprint_tags(["oh-my-zsh", "vscode"])
        self.assertIn("shell", tags)
        self.assertIn("vscode", tags)
        self.assertEqual(len(tags), len(set(tags)))

    def test_resolve_blueprint_unknown_raises(self):
        with self.assertRaises(ValueError):
            actions.resolve_blueprint_tags(["not-a-real-item"])

    def test_filter_optional_items(self):
        items = [
            {"id": "iterm2", "name": "iTerm2", "category": "Terminal", "description": "Terminal emulator"},
            {"id": "gimp", "name": "GIMP", "category": "Graphics", "description": "Image editor"},
        ]
        self.assertEqual([i["id"] for i in actions.filter_optional_items(items, "term")], ["iterm2"])
        self.assertEqual(len(actions.filter_optional_items(items, None)), 2)

    def test_set_optional_bulk_persists_merged_list(self):
        with patch.object(actions, "set_enabled_optional_ids") as save:
            new_ids = actions.set_optional_bulk(["iterm2"], True, {"kitty"})
            self.assertEqual(set(new_ids), {"iterm2", "kitty"})
            save.assert_called_once_with(new_ids)
            self.assertEqual(actions.set_optional_bulk(["kitty"], False, {"kitty", "iterm2"}), ["iterm2"])
            with self.assertRaises(ValueError):
                actions.set_optional_bulk(["nope"], True, set())

class TestPlaybookAndCleanupValidation(unittest.TestCase):
    def test_normalize_playbook(self):
        self.assertEqual(actions.normalize_playbook("cleanup"), "cleanup.yml")
        self.assertEqual(actions.normalize_playbook(None), "site.yml")
        with self.assertRaises(ValueError):
            actions.normalize_playbook("../../etc/passwd")

    def test_parse_tags(self):
        self.assertEqual(actions.parse_tags("a, b,,c"), ["a", "b", "c"])
        self.assertEqual(actions.parse_tags(["x", " y "]), ["x", "y"])
        self.assertIsNone(actions.parse_tags(""))
        self.assertIsNone(actions.parse_tags(None))

    def test_validate_cleanup_tags(self):
        self.assertEqual(actions.validate_cleanup_tags(["xcode", "report"]), ["xcode", "report"])
        with self.assertRaises(ValueError):
            actions.validate_cleanup_tags(["bogus"])


class TestScanOutdated(unittest.TestCase):
    def test_nothing_installed(self):
        with patch.object(actions.shutil, "which", return_value=None), patch.object(
            actions.os.path, "exists", return_value=False
        ):
            results = actions.scan_outdated()
        self.assertEqual([r["id"] for r in results], ["brew", "mas", "msupdate", "pipx", "uv", "system"])
        self.assertTrue(all(not r["available"] for r in results))
        report = actions.format_outdated_report(results)
        self.assertIn("Not installed", report)

    def test_brew_outdated_and_up_to_date(self):
        def fake_which(name):
            return f"/usr/bin/{name}" if name in ("brew", "mas") else None

        def fake_run(cmd, **kwargs):
            out = "wget (1.0) < 1.1\ngit (2.0) < 2.1\n" if cmd[0] == "brew" else ""
            return MagicMock(stdout=out, stderr="", returncode=0)

        with patch.object(actions.shutil, "which", side_effect=fake_which), patch.object(
            actions.os.path, "exists", return_value=False
        ), patch.object(actions.subprocess, "run", side_effect=fake_run):
            results = {r["id"]: r for r in actions.scan_outdated()}
        self.assertTrue(results["brew"]["available"])
        self.assertFalse(results["brew"]["up_to_date"])
        self.assertEqual(len(results["brew"]["items"]), 2)
        self.assertTrue(results["mas"]["up_to_date"])

    def test_scan_error_is_captured(self):
        with patch.object(actions.shutil, "which", side_effect=lambda n: "/x" if n == "brew" else None), patch.object(
            actions.os.path, "exists", return_value=False
        ), patch.object(actions.subprocess, "run", side_effect=OSError("boom")):
            brew = actions.scan_outdated()[0]
        self.assertEqual(brew["error"], "boom")


class TestScheduleManager(unittest.TestCase):
    def test_parse_and_format_time(self):
        self.assertEqual(sm.parse_time_input("2:30 PM"), (14, 30))
        self.assertEqual(sm.parse_time_input("09:05"), (9, 5))
        self.assertIsNone(sm.parse_time_input("25:00"))
        self.assertEqual(sm.format_schedule_time(14, 30), "2:30 PM (14:30)")

    def test_schedule_roundtrip_in_temp_vars(self):
        with tempfile.TemporaryDirectory() as td:
            vf = os.path.join(td, "all.yml")
            with open(vf, "w") as f:
                f.write("schedule_daily_hour: 9\nschedule_daily_minute: 0\nschedule_include_cleanup: true\nschedule_include_updates: true\n")
            sm.update_schedule_in_vars(6, 45, False, True, vars_file=vf)
            self.assertEqual(sm.get_current_schedule(vars_file=vf), (6, 45, False, True))

    def test_daemon_log_missing(self):
        with patch.object(sm, "get_daemon_log_path", return_value="/nonexistent/bushel.log"):
            res = sm.get_daemon_log(lines=10)
        self.assertFalse(res["exists"])
        self.assertEqual(res["log_file"], "/nonexistent/bushel.log")


class TestLogChunk(unittest.TestCase):
    def test_offset_tailing_returns_only_new_content(self):
        with tempfile.TemporaryDirectory() as td:
            log = os.path.join(td, "run.log")
            with open(log, "w") as f:
                f.write("first\n")
            record = {"run_id": "r1", "status": "running", "success": None, "log_file": log}
            with patch.object(state, "get_run_record", return_value=record):
                c1 = state.get_log_chunk("r1", 0)
                self.assertEqual(c1["content"], "first\n")
                self.assertFalse(c1["done"])
                with open(log, "a") as f:
                    f.write("second\n")
                record["status"] = "success"
                c2 = state.get_log_chunk("r1", c1["offset"])
            self.assertEqual(c2["content"], "second\n")
            self.assertTrue(c2["done"])

    def test_unknown_run(self):
        with patch.object(state, "get_run_record", return_value=None):
            c = state.get_log_chunk("missing", 0)
        self.assertEqual(c["status"], "unknown")
        self.assertTrue(c["done"])


if __name__ == "__main__":
    unittest.main()
