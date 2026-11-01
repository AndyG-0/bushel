#!/usr/bin/env python3
"""
Unit tests for cli/main.py (Unified CLI subcommands and JSON output parity)
"""

import io
import os
import sys
import json
import unittest
from contextlib import redirect_stdout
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


if __name__ == "__main__":
    unittest.main()
