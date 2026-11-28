#!/usr/bin/env python3
"""
Tests for Shell scripts syntax, isolated bootstrap installation, and CLI entrypoint (bushel).
"""

import os
import sys
import json
import tempfile
import subprocess
import unittest

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestShellScripts(unittest.TestCase):
    """Tests for shell scripts validation and isolated bootstrap/CLI execution."""

    def test_bash_syntax_check(self):
        scripts = [
            "bushel",
            "scripts/bootstrap.sh",
            "channels/bootstrap.sh",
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
        self.assertIn("Environment: local", res.stdout)
        self.assertIn("bushel", res.stdout)
        self.assertIn("--cleanup", res.stdout)
        self.assertIn("--update", res.stdout)
        self.assertIn("--schedule", res.stdout)
        self.assertIn("--report", res.stdout)


    def test_bushel_unknown_command_exits_2(self):
        bushel_bin = os.path.join(REPO_ROOT, "bushel")
        res = subprocess.run(
            ["bash", bushel_bin, "definitely-not-a-command"],
            cwd=REPO_ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
        )
        self.assertEqual(res.returncode, 2)
        self.assertEqual(res.stdout, "")
        self.assertIn("unknown command", res.stderr)

    def test_bushel_without_tty_does_not_start_tui(self):
        bushel_bin = os.path.join(REPO_ROOT, "bushel")
        res = subprocess.run(
            ["bash", bushel_bin],
            cwd=REPO_ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("TTY", res.stderr)

    def test_scripts_executable_permissions(self):
        scripts = [
            "bushel",
            "scripts/bootstrap.sh",
            "channels/bootstrap.sh",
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

    def test_bootstrap_creates_isolated_channel_install_not_symlink(self):
        """
        Verify bootstrap.sh copies the repo into $HOME/.local/share/bushel/channels/<channel>
        and creates a standalone launcher script (not a symlink) at $HOME/.local/bin/bushel.
        """
        with tempfile.TemporaryDirectory() as fake_home:
            env = os.environ.copy()
            env["HOME"] = fake_home
            env.pop("BUSHEL_ENV", None)
            env.pop("BUSHEL_CHANNEL", None)
            env.pop("BUSHEL_SHARE_DIR", None)
            env.pop("BUSHEL_STATE_DIR", None)
            env.pop("BUSHEL_REPORTS_DIR", None)

            bootstrap_script = os.path.join(REPO_ROOT, "scripts", "bootstrap.sh")
            res = subprocess.run(
                ["bash", bootstrap_script, "--skip-deps", "--channel", "test"],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"Bootstrap failed:\n{res.stderr}\n{res.stdout}")

            global_bin = os.path.join(fake_home, ".local", "bin", "bushel")
            channel_dir = os.path.join(fake_home, ".local", "share", "bushel", "channels", "test")
            active_ch_file = os.path.join(fake_home, ".local", "share", "bushel", "active_channel")

            # Must exist and MUST NOT be a symlink to the dev workspace
            self.assertTrue(os.path.exists(global_bin))
            self.assertFalse(os.path.islink(global_bin), "~/.local/bin/bushel should not be a symlink")
            self.assertTrue(os.access(global_bin, os.X_OK))

            # Channel directory and active_channel file must be populated
            self.assertTrue(os.path.exists(os.path.join(channel_dir, "bushel")))
            self.assertTrue(os.path.exists(active_ch_file))
            with open(active_ch_file, "r", encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), "test")

            # Running global ~/.local/bin/bushel should execute in "global" mode from channel_dir
            status_res = subprocess.run(
                [global_bin, "status", "--json"],
                cwd=fake_home,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(status_res.returncode, 0, f"Global bushel status failed:\n{status_res.stderr}")
            data = json.loads(status_res.stdout)
            self.assertEqual(data["environment"], "global")
            self.assertEqual(data["channel"]["active_channel"], "test")
            self.assertEqual(os.path.realpath(data["workspace_dir"]), os.path.realpath(channel_dir))


if __name__ == "__main__":
    unittest.main()
