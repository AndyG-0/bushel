#!/usr/bin/env python3
"""
Integration tests for gui/server.py (REST API & Static Assets for CLI/GUI Parity)
"""

import os
import sys
import json
import threading
import urllib.request
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from gui.server import create_server


class TestGUIServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server(host="127.0.0.1", port=0)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _get_json(self, path):
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path, payload):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_static_frontend_served(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("macOS Blueprint Setup", html)

        with urllib.request.urlopen(f"{self.base_url}/styles.css", timeout=5) as resp:
            self.assertEqual(resp.status, 200)

        with urllib.request.urlopen(f"{self.base_url}/app.js", timeout=5) as resp:
            self.assertEqual(resp.status, 200)

    def test_api_status_parity(self):
        data = self._get_json("/api/status")
        self.assertIn("last_run", data)
        self.assertIn("channel", data)
        self.assertIn("brew_autoupdate", data)
        self.assertIn("schedule", data)
        self.assertIn("catalog_summary", data)
        self.assertIn("disk", data)

    def test_api_catalog_and_storage(self):
        cat = self._get_json("/api/catalog")
        self.assertIn("core", cat)
        self.assertIn("optional", cat)
        self.assertIn("vscode_extensions", cat)

        st = self._get_json("/api/storage")
        self.assertIn("disk", st)
        self.assertIn("categories", st)

    def test_api_channel_and_logs(self):
        ch = self._get_json("/api/channel")
        self.assertIn("active_channel", ch)
        self.assertIn("available_channels", ch)

        sync_res = self._post_json("/api/channel", {"action": "sync", "dry_run": True})
        self.assertTrue(sync_res["ok"])

        logs = self._get_json("/api/logs")
        self.assertIn("last_run", logs)
        self.assertIn("history", logs)
        self.assertIn("log", logs)


if __name__ == "__main__":
    unittest.main()
