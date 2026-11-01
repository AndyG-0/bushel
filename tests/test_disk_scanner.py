#!/usr/bin/env python3
"""
Unit tests for cli/disk_scanner.py
"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock
import subprocess

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from cli.disk_scanner import (
    format_bytes,
    get_folder_size_fast,
    get_category_sizes,
    get_disk_summary,
)


class TestDiskScanner(unittest.TestCase):
    """Tests for disk_scanner utility functions."""

    def test_format_bytes_zero_and_negative(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(-100), "0 B")

    def test_format_bytes_scales(self):
        self.assertEqual(format_bytes(500), "500.00 B")
        self.assertEqual(format_bytes(1024), "1.00 KB")
        self.assertEqual(format_bytes(1024 * 1024), "1.00 MB")
        self.assertEqual(format_bytes(1024 * 1024 * 1024), "1.00 GB")
        self.assertEqual(format_bytes(1024 * 1024 * 1024 * 1024), "1.00 TB")
        self.assertEqual(format_bytes(1536), "1.50 KB")
        self.assertEqual(format_bytes(1024 * 1024 * 2.5), "2.50 MB")

    def test_get_folder_size_fast_non_existent(self):
        # Non-existent path should safely return 0
        self.assertEqual(get_folder_size_fast("/path/does/not/exist/99999"), 0)

    @patch("subprocess.run")
    def test_get_folder_size_fast_success(self, mock_run):
        # Mock du -sk output: '2048\t/some/path\n' (2048 KB -> 2097152 Bytes)
        mock_run.return_value = MagicMock(returncode=0, stdout="2048\t/some/path\n")
        with patch("os.path.exists", return_value=True):
            size = get_folder_size_fast("/some/path")
            self.assertEqual(size, 2048 * 1024)
            mock_run.assert_called_once_with(
                ["du", "-sk", "/some/path"],
                capture_output=True,
                text=True,
                timeout=2,
            )

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="du", timeout=2))
    def test_get_folder_size_fast_timeout(self, mock_run):
        with patch("os.path.exists", return_value=True):
            self.assertEqual(get_folder_size_fast("/some/slow/path"), 0)

    @patch("subprocess.run", side_effect=OSError("Command failed"))
    def test_get_folder_size_fast_os_error(self, mock_run):
        with patch("os.path.exists", return_value=True):
            self.assertEqual(get_folder_size_fast("/some/err/path"), 0)

    @patch("cli.disk_scanner.get_folder_size_fast", return_value=1024 * 1024 * 50)  # 50 MB per path
    def test_get_category_sizes_structure(self, mock_size):
        categories = get_category_sizes()
        self.assertIsInstance(categories, list)
        self.assertGreater(len(categories), 0)

        required_keys = {"id", "tag", "name", "paths", "safe", "selected", "size_bytes", "size_human"}
        category_ids = set()

        for cat in categories:
            self.assertTrue(required_keys.issubset(cat.keys()))
            self.assertIsInstance(cat["paths"], list)
            self.assertIsInstance(cat["size_bytes"], int)
            self.assertIsInstance(cat["size_human"], str)
            self.assertTrue(cat["selected"])
            self.assertTrue(cat["safe"])
            category_ids.add(cat["id"])

        # Verify standard categories are present
        expected_ids = {"lume", "containers", "xcode", "dev", "tmp", "apps", "system"}
        self.assertTrue(expected_ids.issubset(category_ids))

    @patch("shutil.disk_usage")
    def test_get_disk_summary(self, mock_disk_usage):
        # 1,000,000,000 total, 400,000,000 used, 600,000,000 free -> 40.0% used
        mock_disk_usage.return_value = (1000000000, 400000000, 600000000)
        summary = get_disk_summary()

        self.assertEqual(summary["total_bytes"], 1000000000)
        self.assertEqual(summary["used_bytes"], 400000000)
        self.assertEqual(summary["free_bytes"], 600000000)
        self.assertEqual(summary["percent_used"], 40.0)
        self.assertIn("B", summary["total"])
        self.assertIn("B", summary["used"])
        self.assertIn("B", summary["free"])


if __name__ == "__main__":
    unittest.main()
