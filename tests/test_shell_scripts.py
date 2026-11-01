#!/usr/bin/env python3
"""
Tests for Shell scripts syntax and CLI entrypoint (bushel).
"""

import os
import sys
import subprocess
import unittest

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestShellScripts(unittest.TestCase):
    """Tests for shell scripts validation."""

    def test_bash_syntax_check(self):
        scripts = [
            "bushel",
            "scripts/bootstrap.sh",
            "scripts/run_cleanup.sh",
        ]
        for script in scripts:
            script_path = os.path.join(REPO_ROOT, script)
            self.assertTrue(os.path.exists(script_path), f"Script not found: {script}")

            # Run bash -n for syntax validation
            res = subprocess.run(
                ["bash", "-n", script_path],
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                res.returncode,
                0,
                f"Bash syntax error in {script}:\n{res.stderr}",
            )

    def test_bushel_help_flag(self):
        bushel_bin = os.path.join(REPO_ROOT, "bushel")
        res = subprocess.run(
            ["bash", bushel_bin, "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0)
        self.assertIn("macOS Ansible Management Suite", res.stdout)
        self.assertIn("bushel", res.stdout)
        self.assertIn("--cleanup", res.stdout)
        self.assertIn("--update", res.stdout)
        self.assertIn("--schedule", res.stdout)
        self.assertIn("--report", res.stdout)

    def test_scripts_executable_permissions(self):
        scripts = [
            "bushel",
            "scripts/bootstrap.sh",
            "scripts/run_cleanup.sh",
            "scripts/generate_html_report.py",
            "cli/disk_scanner.py",
            "cli/tui.py",
        ]
        for script in scripts:
            script_path = os.path.join(REPO_ROOT, script)
            if os.path.exists(script_path):
                self.assertTrue(
                    os.access(script_path, os.X_OK),
                    f"{script} should have executable permissions (chmod +x)",
                )


if __name__ == "__main__":
    unittest.main()
