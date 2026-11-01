#!/usr/bin/env python3
"""
Tests for Ansible Playbooks, Roles, Inventory, Channels Manifest, and Template integrity.
"""

import os
import sys
import json
import shutil
import subprocess
import unittest

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestAnsiblePlaybooks(unittest.TestCase):
    """Tests to verify playbook syntax, roles, inventory, channels, and templates."""

    def setUp(self):
        self.playbooks_dir = os.path.join(REPO_ROOT, "playbooks")
        self.inventory_file = os.path.join(REPO_ROOT, "inventory", "hosts.ini")
        self.roles_dir = os.path.join(REPO_ROOT, "roles")
        self.channels_file = os.path.join(REPO_ROOT, "channels", "channels.json")

    def test_required_playbooks_exist(self):
        expected_playbooks = [
            "cleanup.yml",
            "update.yml",
            "schedule.yml",
            "setup.yml",
            "site.yml",
        ]
        for pb in expected_playbooks:
            pb_path = os.path.join(self.playbooks_dir, pb)
            self.assertTrue(os.path.exists(pb_path), f"Missing expected playbook: {pb}")

    def test_required_roles_exist(self):
        expected_roles = [
            "setup_homebrew",
            "setup_shell",
            "setup_languages",
            "setup_podman",
            "setup_vscode",
            "setup_optional",
            "cleanup_lume",
            "cleanup_containers",
            "cleanup_xcode",
            "cleanup_dev_caches",
            "cleanup_tmp",
            "cleanup_app_caches",
            "cleanup_system",
            "report_generator",
            "schedule_daemon",
            "update_brew",
            "update_mas",
            "update_software",
            "update_system",
        ]
        for role in expected_roles:
            role_task = os.path.join(self.roles_dir, role, "tasks", "main.yml")
            self.assertTrue(os.path.exists(role_task), f"Missing task for role: {role}")

    def test_channels_manifest_valid(self):
        self.assertTrue(os.path.exists(self.channels_file))
        with open(self.channels_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("channels", data)
        for ch in ("stable", "test", "edge"):
            self.assertIn(ch, data["channels"])
            self.assertTrue(data["channels"][ch].get("tag"))

    def test_ansible_syntax_check(self):
        """Run ansible-playbook --syntax-check on each playbook if ansible is installed."""
        if not shutil.which("ansible-playbook"):
            self.skipTest("ansible-playbook not found in PATH; skipping syntax check")

        playbooks = [
            "cleanup.yml",
            "update.yml",
            "schedule.yml",
            "setup.yml",
            "site.yml",
        ]
        for pb in playbooks:
            pb_path = os.path.join(self.playbooks_dir, pb)
            res = subprocess.run(
                ["ansible-playbook", pb_path, "--syntax-check"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Syntax check failed for {pb}:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}",
            )

    def test_inventory_file(self):
        self.assertTrue(os.path.exists(self.inventory_file))
        with open(self.inventory_file, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("[macbook]", content)
        self.assertIn("localhost", content)

    def test_plist_template_tags(self):
        template_paths = [
            os.path.join(self.roles_dir, "schedule_daemon", "templates", "io.bushel.maintenance.plist.j2"),
            os.path.join(REPO_ROOT, "templates", "io.bushel.maintenance.plist.j2"),
        ]
        for tp in template_paths:
            if os.path.exists(tp):
                with open(tp, "r", encoding="utf-8") as f:
                    content = f.read()
                self.assertIn("{{ schedule_daily_hour }}", content)
                self.assertIn("{{ schedule_daily_minute }}", content)
                self.assertIn('<plist version="1.0">', content)


if __name__ == "__main__":
    unittest.main()
