#!/usr/bin/env python3
"""
Unit tests for cli/state_manager.py (Playbook run status, history, and log tracking)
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

import cli.state_manager as sm


class TestStateAndLogs(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_dir = os.path.join(self.temp_dir.name, "state")
        self.logs_dir = os.path.join(self.temp_dir.name, "logs")
        self.status_file = os.path.join(self.state_dir, "status.json")
        self.history_file = os.path.join(self.state_dir, "history.json")

        self.p1 = patch.object(sm, "STATE_DIR", self.state_dir)
        self.p2 = patch.object(sm, "LOGS_DIR", self.logs_dir)
        self.p3 = patch.object(sm, "STATUS_FILE", self.status_file)
        self.p4 = patch.object(sm, "HISTORY_FILE", self.history_file)
        for p in (self.p1, self.p2, self.p3, self.p4):
            p.start()

    def tearDown(self):
        for p in (self.p1, self.p2, self.p3, self.p4):
            p.stop()
        self.temp_dir.cleanup()

    def test_initial_status_never_run(self):
        st = sm.get_last_run_status()
        self.assertEqual(st["status"], "never_run")
        self.assertIsNone(st["success"])
        self.assertEqual(sm.get_run_history(), [])

    @patch("subprocess.Popen")
    def test_execute_playbook_success_and_logs(self, mock_popen):
        mock_proc = MagicMock()
        mock_proc.stdout = ["PLAY [setup] ***\n", "TASK [brew] ***\n", "ok: [localhost]\n"]
        mock_proc.returncode = 0
        mock_popen.return_value = mock_proc

        rec = sm.execute_playbook(
            "setup.yml",
            tags=["core", "brew"],
            dry_run=True,
            stream_output=False,
            channel="edge",
        )
        self.assertTrue(rec["success"])
        self.assertEqual(rec["status"], "success")
        self.assertEqual(rec["exit_code"], 0)
        self.assertEqual(rec["channel"], "edge")
        self.assertTrue(rec["dry_run"])

        # Verify persisted status and history
        last = sm.get_last_run_status()
        self.assertEqual(last["run_id"], rec["run_id"])
        self.assertTrue(last["success"])

        hist = sm.get_run_history()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["run_id"], rec["run_id"])

        # Verify log content retrieval
        log_data = sm.get_log_content(run_id=rec["run_id"])
        self.assertIn("PLAY [setup]", log_data["content"])
        self.assertIn("ok: [localhost]", log_data["content"])

    @patch("subprocess.Popen")
    def test_execute_playbook_failure_recorded(self, mock_popen):
        mock_proc = MagicMock()
        mock_proc.stdout = ["FATAL: task failed\n"]
        mock_proc.returncode = 2
        mock_popen.return_value = mock_proc

        rec = sm.execute_playbook("cleanup.yml", stream_output=False)
        self.assertFalse(rec["success"])
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()
