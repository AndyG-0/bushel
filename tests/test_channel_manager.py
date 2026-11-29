#!/usr/bin/env python3
"""
Unit tests for cli/channel_manager.py (edge, test, stable channels & GitHub sync)
"""

import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from cli.channel_manager import (
    get_channel_settings,
    update_channel_settings,
    fetch_channels_manifest,
    get_channel_status,
    sync_channel,
)


class TestChannelManager(unittest.TestCase):
    def setUp(self):
        sample_vars = """---
release_channel: "stable"
channels_manifest_url: "https://invalid.example.local/channels.json"
schedule_auto_pull: true
schedule_rerun_playbook: true
"""
        self.tf = tempfile.NamedTemporaryFile("w+", delete=False, encoding="utf-8")
        self.tf.write(sample_vars)
        self.tf.close()
        self.vars_path = self.tf.name

    def tearDown(self):
        if os.path.exists(self.vars_path):
            os.unlink(self.vars_path)

    def test_get_and_update_channel_settings(self):
        st = get_channel_settings(vars_file=self.vars_path)
        self.assertEqual(st["channel"], "stable")
        self.assertTrue(st["auto_pull"])
        self.assertTrue(st["rerun_playbook"])

        updated = update_channel_settings(
            channel="edge",
            auto_pull=False,
            rerun_playbook=False,
            vars_file=self.vars_path,
        )
        self.assertEqual(updated["channel"], "edge")
        self.assertFalse(updated["auto_pull"])
        self.assertFalse(updated["rerun_playbook"])

        with self.assertRaises(ValueError):
            update_channel_settings(channel="invalid_channel", vars_file=self.vars_path)

    def test_fetch_channels_manifest_fallback(self):
        manifest = fetch_channels_manifest("http://127.0.0.1:9/unreachable.json", timeout=1)
        self.assertIn("channels", manifest)
        for ch in ("stable", "test", "edge"):
            self.assertIn(ch, manifest["channels"])
            self.assertIn("tag", manifest["channels"][ch])

    def test_channel_status_and_dry_run_sync(self):
        update_channel_settings(channel="test", vars_file=self.vars_path)
        status = get_channel_status(vars_file=self.vars_path)
        self.assertEqual(status["active_channel"], "test")
        self.assertEqual(status["target_tag"], "v1.1.0-rc.1")

        sync_res = sync_channel(
            channel="edge",
            rerun_playbook=False,
            dry_run=True,
            vars_file=self.vars_path,
        )
        self.assertEqual(sync_res["channel"], "edge")
        self.assertEqual(sync_res["target_tag"], "v1.1.0-edge")
        self.assertTrue(sync_res["synced"])

    def test_global_channel_directory_isolation(self):
        with tempfile.TemporaryDirectory() as tmp_share:
            old_share = os.environ.get("BUSHEL_SHARE_DIR")
            old_env = os.environ.get("BUSHEL_ENV")
            try:
                os.environ["BUSHEL_SHARE_DIR"] = tmp_share
                os.environ["BUSHEL_ENV"] = "global"
                os.environ["BUSHEL_SETTINGS_FILE"] = os.path.join(tmp_share, "settings.yml")
                update_channel_settings(channel="edge")
                active_file = os.path.join(tmp_share, "active_channel")
                self.assertTrue(os.path.exists(active_file))
                with open(active_file, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read().strip(), "edge")
                edge_dir = os.path.join(tmp_share, "channels", "edge")
                self.assertTrue(os.path.exists(os.path.join(edge_dir, "bushel")))
            finally:
                if old_share is None:
                    os.environ.pop("BUSHEL_SHARE_DIR", None)
                else:
                    os.environ["BUSHEL_SHARE_DIR"] = old_share
                if old_env is None:
                    os.environ.pop("BUSHEL_ENV", None)
                else:
                    os.environ["BUSHEL_ENV"] = old_env
                os.environ.pop("BUSHEL_SETTINGS_FILE", None)


if __name__ == "__main__":
    unittest.main()
