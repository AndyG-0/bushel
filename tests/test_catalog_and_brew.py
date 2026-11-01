#!/usr/bin/env python3
"""
Unit tests for cli/catalog.py and cli/brew_manager.py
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

from cli.catalog import (
    CORE_BLUEPRINT_ITEMS,
    OPTIONAL_CATALOG_ITEMS,
    get_enabled_optional_ids,
    set_optional_package_enabled,
    get_full_catalog_summary,
)
from cli.brew_manager import (
    get_brew_autoupdate_settings,
    update_brew_autoupdate_settings,
)


class TestCatalogAndBrew(unittest.TestCase):
    def setUp(self):
        self.sample_vars = """---
brew_autoupdate_enabled: true
brew_autoupdate_interval: 86400
update_homebrew: true
update_homebrew_casks_greedy: true
homebrew_cleanup_prune_all: true

optional_packages_enabled:
  - iterm2
  - copyq
"""
        self.tf = tempfile.NamedTemporaryFile("w+", delete=False, encoding="utf-8")
        self.tf.write(self.sample_vars)
        self.tf.close()
        self.vars_path = self.tf.name

    def tearDown(self):
        if os.path.exists(self.vars_path):
            os.unlink(self.vars_path)

    def test_core_and_optional_catalog_definitions(self):
        core_ids = {item["id"] for item in CORE_BLUEPRINT_ITEMS}
        for expected in (
            "homebrew",
            "oh-my-zsh",
            "powerlevel10k",
            "nerd-fonts",
            "python",
            "node",
            "rust",
            "go",
            "java",
            "dotnet",
            "ruby",
            "swift",
            "c-cpp",
            "lua",
            "podman",
            "vscode",
        ):
            self.assertIn(expected, core_ids)

        opt_ids = {item["id"] for item in OPTIONAL_CATALOG_ITEMS}
        for expected_opt in ("iterm2", "kitty", "google-chrome", "claude", "db-browser-for-sqlite"):
            self.assertIn(expected_opt, opt_ids)

    def test_optional_packages_enable_disable(self):
        initial = get_enabled_optional_ids(vars_file=self.vars_path)
        self.assertEqual(initial, ["iterm2", "copyq"])

        updated = set_optional_package_enabled("kitty", enabled=True, vars_file=self.vars_path)
        self.assertIn("kitty", updated)
        self.assertEqual(get_enabled_optional_ids(vars_file=self.vars_path), ["iterm2", "copyq", "kitty"])

        updated2 = set_optional_package_enabled("iterm2", enabled=False, vars_file=self.vars_path)
        self.assertNotIn("iterm2", updated2)
        self.assertEqual(get_enabled_optional_ids(vars_file=self.vars_path), ["copyq", "kitty"])

        with self.assertRaises(ValueError):
            set_optional_package_enabled("nonexistent-pkg-xyz", enabled=True, vars_file=self.vars_path)

    def test_full_catalog_summary_structure(self):
        summary = get_full_catalog_summary(vars_file=self.vars_path)
        self.assertIn("core", summary)
        self.assertIn("optional", summary)
        self.assertIn("vscode_extensions", summary)
        self.assertEqual(summary["core_total_count"], len(CORE_BLUEPRINT_ITEMS))
        self.assertEqual(summary["optional_total_count"], len(OPTIONAL_CATALOG_ITEMS))

    def test_brew_autoupdate_settings_read_write(self):
        st = get_brew_autoupdate_settings(vars_file=self.vars_path)
        self.assertTrue(st["enabled"])
        self.assertEqual(st["interval_seconds"], 86400)
        self.assertTrue(st["greedy_casks"])

        updated = update_brew_autoupdate_settings(
            enabled=False,
            interval_seconds=43200,
            greedy_casks=False,
            cleanup_prune_all=False,
            configure_native_tap=False,
            vars_file=self.vars_path,
        )
        self.assertFalse(updated["enabled"])
        self.assertEqual(updated["interval_seconds"], 43200)
        self.assertFalse(updated["greedy_casks"])
        self.assertFalse(updated["cleanup_prune_all"])


if __name__ == "__main__":
    unittest.main()
