#!/usr/bin/env python3
"""
Unit tests for cli/main.py (Unified CLI subcommands and JSON output parity)
"""

import io
import os
import sys
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from cli.main import main as cli_main


class TestCLIMain(unittest.TestCase):
    def _run_cli_json(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(argv + ["--json"])
        out = buf.getvalue()
        return rc, json.loads(out)

    def test_cli_status_json(self):
        rc, data = self._run_cli_json(["status"])
        self.assertEqual(rc, 0)
        self.assertEqual(data["environment"], "local")
        self.assertIn("workspace_dir", data)
        self.assertIn("reports_dir", data)
        self.assertIn("last_run", data)
        self.assertIn("channel", data)
        self.assertIn("brew_autoupdate", data)
        self.assertIn("schedule", data)
        self.assertIn("catalog_summary", data)
        self.assertIn("disk", data)

    def test_cli_channel_status_json(self):
        rc, data = self._run_cli_json(["channel", "status"])
        self.assertEqual(rc, 0)
        self.assertIn("active_channel", data)
        self.assertIn("available_channels", data)
        self.assertIn("edge", data["available_channels"])
        self.assertIn("test", data["available_channels"])
        self.assertIn("stable", data["available_channels"])

    def test_cli_optional_list_json(self):
        rc, data = self._run_cli_json(["optional", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("core", data)
        self.assertIn("optional", data)

    def test_cli_brew_autoupdate_status_json(self):
        rc, data = self._run_cli_json(["brew-autoupdate", "status"])
        self.assertEqual(rc, 0)
        self.assertIn("enabled", data)
        self.assertIn("greedy_casks", data)

    def test_cli_logs_history_json(self):
        rc, data = self._run_cli_json(["logs", "--history"])
        self.assertEqual(rc, 0)
        self.assertIsInstance(data, list)

    @patch("cli.main.execute_playbook")
    def test_cli_run_subcommand(self, mock_exec):
        mock_exec.return_value = {"run_id": "run-1", "success": True, "status": "success"}
        rc, data = self._run_cli_json(["run", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["success"])
        mock_exec.assert_called_once()
        self.assertEqual(mock_exec.call_args[0][0], "site.yml")

    @patch("cli.main.execute_playbook")
    def test_cli_setup_subcommand(self, mock_exec):
        mock_exec.return_value = {"run_id": "test-1", "success": True, "status": "success"}
        rc, data = self._run_cli_json(["setup", "--core", "--shell", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["success"])
        mock_exec.assert_called_once()

    # ---- Script-safety: output modes, exit codes, parity subcommands ----
    def _run_cli(self, argv, env=None):
        out, errbuf = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, env or {}, clear=False), redirect_stdout(out), redirect_stderr(errbuf):
            rc = cli_main(argv)
        return rc, out.getvalue(), errbuf.getvalue()

    def test_json_flag_before_subcommand(self):
        rc, out, _ = self._run_cli(["--json", "channel", "status"])
        self.assertEqual(rc, 0)
        self.assertIn("active_channel", json.loads(out))

    def test_env_output_mode_json(self):
        rc, out, _ = self._run_cli(["channel", "status"], env={"BUSHEL_OUTPUT": "json"})
        self.assertEqual(rc, 0)
        self.assertIn("active_channel", json.loads(out))

    def test_plain_output_is_tab_separated_without_emoji(self):
        rc, out, _ = self._run_cli(["update", "--list-targets", "--plain"])
        self.assertEqual(rc, 0)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertTrue(lines)
        for ln in lines:
            self.assertIn("\t", ln)
            self.assertTrue(ln.isascii(), ln)
        self.assertTrue(any(ln.startswith("brew\t") for ln in lines))

    def test_non_tty_defaults_to_plain(self):
        # StringIO stdout is not a TTY, so plain mode must be chosen automatically.
        rc, out, _ = self._run_cli(["update", "--list-targets"], env={"BUSHEL_OUTPUT": ""})
        self.assertEqual(rc, 0)
        self.assertTrue(all(ln.isascii() for ln in out.splitlines()))

    def test_invalid_update_target_exits_2_with_stderr(self):
        rc, out, err = self._run_cli(["update", "bogus"])
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("bogus", err)

    def test_invalid_channel_exits_2(self):
        rc, _, err = self._run_cli(["channel", "set", "nightly"])
        self.assertEqual(rc, 2)
        self.assertTrue(err.strip())

    def test_unknown_subcommand_exits_2(self):
        rc, _, _ = self._run_cli(["definitely-not-a-command"])
        self.assertEqual(rc, 2)

    def test_invalid_cleanup_category_exits_2(self):
        rc, _, err = self._run_cli(["cleanup", "-c", "bogus", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("bogus", err)

    @patch("cli.main._require_ansible", lambda: None)
    @patch("cli.main.execute_playbook")
    def test_update_multiple_targets(self, mock_exec):
        mock_exec.return_value = {"run_id": "u-1", "success": True, "status": "success"}
        rc, data = self._run_cli_json(["update", "brew", "mas", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_exec.call_args[0][0], "update.yml")
        self.assertEqual(mock_exec.call_args[1]["tags"], ["brew", "casks", "mas"])
        self.assertTrue(mock_exec.call_args[1]["dry_run"])

    @patch("cli.main._require_ansible", lambda: None)
    @patch("cli.main.execute_playbook")
    def test_failed_playbook_exits_1(self, mock_exec):
        mock_exec.return_value = {"run_id": "f-1", "success": False, "status": "failed"}
        rc, data = self._run_cli_json(["run", "--dry-run"])
        self.assertEqual(rc, 1)
        self.assertFalse(data["success"])

    @patch("cli.main._require_ansible", lambda: None)
    @patch("cli.main.execute_playbook")
    def test_setup_individual_items(self, mock_exec):
        mock_exec.return_value = {"run_id": "s-1", "success": True, "status": "success"}
        rc, _ = self._run_cli_json(["setup", "--item", "oh-my-zsh", "--item", "vscode", "--dry-run"])
        self.assertEqual(rc, 0)
        tags = mock_exec.call_args[1]["tags"]
        self.assertIn("shell", tags)
        self.assertIn("vscode", tags)

    def test_missing_ansible_exits_3(self):
        with patch("cli.main.shutil.which", return_value=None):
            rc, _, err = self._run_cli(["run", "--dry-run", "--json"])
        self.assertEqual(rc, 3)
        self.assertIn("ansible", err.lower())

    @patch("cli.main.get_category_sizes")
    def test_storage_json(self, mock_sizes):
        mock_sizes.return_value = [{"tag": "xcode", "name": "Xcode", "size_bytes": 10, "size_human": "10 B", "selected": True}]
        rc, data = self._run_cli_json(["storage"])
        self.assertEqual(rc, 0)
        self.assertIn("categories", data)

    @patch("cli.main.actions.scan_outdated")
    def test_outdated_json(self, mock_scan):
        mock_scan.return_value = [{"id": "brew", "name": "Homebrew", "kind": "outdated", "available": True,
                                   "up_to_date": False, "items": ["wget"], "raw": "wget", "error": None}]
        rc, data = self._run_cli_json(["outdated"])
        self.assertEqual(rc, 0)
        self.assertEqual(data[0]["id"], "brew")

    def test_runs_active_json(self):
        rc, data = self._run_cli_json(["runs", "active"])
        self.assertEqual(rc, 0)
        self.assertIsInstance(data, (list, dict))

    def test_blueprint_json(self):
        with patch("cli.main.get_full_catalog_summary") as mock_cat:
            mock_cat.return_value = {"core": [{"id": "vscode", "name": "VS Code", "category": "IDE", "installed": True, "tags": ["vscode"]}],
                                     "vscode_extensions": [], "core_installed_count": 1, "core_total_count": 1}
            rc, data = self._run_cli_json(["blueprint"])
        self.assertEqual(rc, 0)
        self.assertIn("core", data)


if __name__ == "__main__":
    unittest.main()
