#!/usr/bin/env python3
"""
Unit tests for scripts/generate_html_report.py
"""

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from scripts.generate_html_report import (
    format_bytes,
    get_file_category,
    get_folder_category,
    is_folder_filtered,
    load_config_from_yaml,
    get_active_config,
    get_folder_size_bytes,
    scan_large_folders,
    get_filter_rules_for_display,
    enforce_retention,
    generate_html,
    get_disk_stats,
    scan_brew_upgrades,
    scan_mas_upgrades,
    scan_npm_upgrades,
    scan_pnpm_upgrades,
    scan_pipx_upgrades,
    scan_uv_upgrades,
    scan_msupdate_upgrades,
    scan_system_upgrades,
    scan_all_upgrades,
    DEFAULT_FILTER_RULES,
)


class TestGenerateHTMLReport(unittest.TestCase):
    """Tests for HTML report generation and folder scanner functions."""

    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(-50), "0 B")
        self.assertEqual(format_bytes(1024), "1.00 KB")
        self.assertEqual(format_bytes(1024 * 1024 * 5), "5.00 MB")
        self.assertEqual(format_bytes(1024 * 1024 * 1024 * 2.5), "2.50 GB")

    def test_get_file_category(self):
        # Disk images & VMs
        cat, badge = get_file_category("/Users/user/Downloads/test.dmg")
        self.assertEqual(cat, "Virtual Machine / Disk Image")
        self.assertEqual(badge, "badge-vm")

        # Archives
        cat, badge = get_file_category("/Users/user/Downloads/archive.tar.gz")
        self.assertEqual(cat, "Archive / Package")
        self.assertEqual(badge, "badge-archive")

        # Media
        cat, badge = get_file_category("/Users/user/Movies/video.mp4")
        self.assertEqual(cat, "Video / Media")
        self.assertEqual(badge, "badge-media")

        # AI Models
        cat, badge = get_file_category("/Users/user/.lmstudio/models/model.gguf")
        self.assertEqual(cat, "AI Model / Weights")
        self.assertEqual(badge, "badge-ai")

        # Developer / Build
        cat, badge = get_file_category("/Users/user/Library/Developer/Xcode/DerivedData/app-abc/build.dylib")
        self.assertEqual(cat, "Developer / Build Artifact")
        self.assertEqual(badge, "badge-dev")

        # Caches
        cat, badge = get_file_category("/Users/user/Library/Caches/Google/Chrome/Default/Cache/data_0")
        self.assertEqual(cat, "Cache / Temp")
        self.assertEqual(badge, "badge-cache")

        # Other
        cat, badge = get_file_category("/Users/user/Documents/report.txt")
        self.assertEqual(cat, "Other")
        self.assertEqual(badge, "badge-other")

    def test_get_folder_category(self):
        # AI Models
        cat, badge = get_folder_category("/Users/user/.lmstudio/models")
        self.assertEqual(cat, "AI Models & Weights")
        self.assertEqual(badge, "badge-ai")

        # Developer / Build
        cat, badge = get_folder_category("/Users/user/workspaces/project-alpha")
        self.assertEqual(cat, "Development & Build")
        self.assertEqual(badge, "badge-dev")

        # Containers & VMs
        cat, badge = get_folder_category("/Users/user/.local/share/containers")
        self.assertEqual(cat, "Containers & VMs")
        self.assertEqual(badge, "badge-vm")

        # Browser & App Caches
        cat, badge = get_folder_category("/Users/user/Library/Caches/Google")
        self.assertEqual(cat, "Browser & App Caches")
        self.assertEqual(badge, "badge-cache")

        # Application Data
        cat, badge = get_folder_category("/Users/user/Library/Application Support/Claude")
        self.assertEqual(cat, "Application Data")
        self.assertEqual(badge, "badge-app")

        # Media & Downloads
        cat, badge = get_folder_category("/Users/user/Downloads")
        self.assertEqual(cat, "Media & Downloads")
        self.assertEqual(badge, "badge-media")

        # System & Temp
        cat, badge = get_folder_category("/private/tmp")
        self.assertEqual(cat, "System & Temp")
        self.assertEqual(badge, "badge-system")

        # Other
        cat, badge = get_folder_category("/Users/user/CustomFolder")
        self.assertEqual(cat, "Other Storage")
        self.assertEqual(badge, "badge-other")

    def test_is_folder_filtered_defaults(self):
        # Default macOS system paths
        self.assertTrue(is_folder_filtered("/Applications"))
        self.assertTrue(is_folder_filtered("/Applications/Slack.app"))
        self.assertTrue(is_folder_filtered("/System"))
        self.assertTrue(is_folder_filtered("/System/Applications"))
        self.assertTrue(is_folder_filtered("/Library"))
        self.assertTrue(is_folder_filtered("/Volumes/ExternalSSD"))
        self.assertTrue(is_folder_filtered("/usr/local/bin"))
        self.assertTrue(is_folder_filtered("/bin"))
        self.assertTrue(is_folder_filtered("/var/log"))

        # User applications & bundles
        user_home = os.path.expanduser("~")
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Applications")))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Applications/Test.app")))
        self.assertTrue(is_folder_filtered("/Users/user/some/app/bundle.app"))
        self.assertTrue(is_folder_filtered("/Users/user/some/library.framework"))

        # macOS TCC / protected paths
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Library/Safari")))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Library/Mail")))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Library/Messages")))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Library/Containers")))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "Library/Group Containers")))

        # VCS & Trash
        self.assertTrue(is_folder_filtered("/Users/user/workspaces/repo/.git"))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, ".Trash")))

        # Valid non-filtered folders
        self.assertFalse(is_folder_filtered(os.path.join(user_home, "workspaces")))
        self.assertFalse(is_folder_filtered(os.path.join(user_home, "Downloads")))
        self.assertFalse(is_folder_filtered(os.path.join(user_home, "Library/Application Support/Claude")))
        self.assertFalse(is_folder_filtered(os.path.join(user_home, "Library/Caches/Google")))

    def test_is_folder_filtered_custom(self):
        custom_filters = ["/Custom/Secret", "**/node_modules", "{{ user_home }}/IgnoredDir"]
        user_home = os.path.expanduser("~")

        self.assertTrue(is_folder_filtered("/Custom/Secret/Data", filter_patterns=custom_filters))
        self.assertTrue(is_folder_filtered("/Users/user/workspaces/app/node_modules", filter_patterns=custom_filters))
        self.assertTrue(is_folder_filtered(os.path.join(user_home, "IgnoredDir/sub"), filter_patterns=custom_filters))
        self.assertFalse(is_folder_filtered("/Users/user/workspaces/app/src", filter_patterns=custom_filters))

    def test_load_config_from_yaml(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as f:
            f.write("""
reports_dir: "/tmp/custom_reports"
report_retention_days: 10
large_file_threshold_mb: 200
large_folder_threshold_mb: 750
report_folder_filter_list:
  - "/Applications"
  - "/CustomFolder"
  - "{{ user_home }}/TestExclude"
""")
            tmp_yaml = f.name

        try:
            cfg = load_config_from_yaml(tmp_yaml)
            self.assertEqual(cfg["reports_dir"], "/tmp/custom_reports")
            self.assertEqual(cfg["report_retention_days"], 10)
            self.assertEqual(cfg["large_file_threshold_mb"], 200)
            self.assertEqual(cfg["large_folder_threshold_mb"], 750)
            self.assertEqual(cfg["report_folder_filter_list"], ["/Applications", "/CustomFolder", "{{ user_home }}/TestExclude"])
        finally:
            if os.path.exists(tmp_yaml):
                os.remove(tmp_yaml)

    @patch("subprocess.run")
    def test_get_folder_size_bytes(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="102400\t/Users/user/Folder\n")
        with patch("os.path.exists", return_value=True), patch("os.path.islink", return_value=False):
            size = get_folder_size_bytes("/Users/user/Folder")
            self.assertEqual(size, 102400 * 1024)

    @patch("scripts.generate_html_report.get_folder_size_bytes")
    def test_scan_large_folders(self, mock_size):
        # Return 800 MB for workspaces/test-app and 200 MB for Downloads
        def size_side_effect(path, timeout=3.0):
            if "test-app" in path:
                return 800 * 1024 * 1024
            elif "Downloads" in path:
                return 200 * 1024 * 1024
            return 0

        mock_size.side_effect = size_side_effect

        with patch("os.path.exists", return_value=True), \
             patch("os.listdir", return_value=["test-app"]), \
             patch("os.path.isdir", return_value=True), \
             patch("os.path.islink", return_value=False):
            
            # Threshold 500 MB
            results = scan_large_folders(threshold_mb=500, filter_patterns=["/Applications"])
            
            # Should only include folders >= 500 MB
            self.assertTrue(any(f["name"] == "test-app" and f["size_bytes"] >= 500 * 1024 * 1024 for f in results))

    @patch("shutil.disk_usage")
    def test_get_disk_stats(self, mock_usage):
        mock_usage.return_value = (500000000000, 200000000000, 300000000000)
        stats = get_disk_stats()
        self.assertEqual(stats["total_bytes"], 500000000000)
        self.assertEqual(stats["used_bytes"], 200000000000)
        self.assertEqual(stats["free_bytes"], 300000000000)
        self.assertEqual(stats["percent_used"], 40.0)

    def test_get_filter_rules_for_display(self):
        patterns = ["/Applications", "/System", "/Custom/Secret/Path"]
        categories = get_filter_rules_for_display(patterns)
        
        self.assertIn("Applications & App Bundles", categories)
        self.assertIn("macOS Core OS & System", categories)
        self.assertIn("User-Defined Exclusion", categories)
        self.assertEqual(categories["User-Defined Exclusion"][0]["pattern"], "/Custom/Secret/Path")

    def test_enforce_retention(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            now = time.time()
            day_seconds = 86400

            # File 1: 1 day old (keep)
            f1 = os.path.join(tmp_dir, "disk_report_2026-08-29_100000.html")
            with open(f1, "w") as f:
                f.write("report 1")
            os.utime(f1, (now - 1 * day_seconds, now - 1 * day_seconds))

            # File 2: 7 days old (purge)
            f2 = os.path.join(tmp_dir, "disk_report_2026-08-23_100000.html")
            with open(f2, "w") as f:
                f.write("report 2")
            os.utime(f2, (now - 7 * day_seconds, now - 7 * day_seconds))

            # File 3: Non-report file (should not be touched)
            f3 = os.path.join(tmp_dir, "latest.html")
            with open(f3, "w") as f:
                f.write("latest")
            os.utime(f3, (now - 10 * day_seconds, now - 10 * day_seconds))

            purged = enforce_retention(reports_dir=tmp_dir, days=5)

            self.assertIn("disk_report_2026-08-23_100000.html", purged)
            self.assertFalse(os.path.exists(f2))
            self.assertTrue(os.path.exists(f1))
            self.assertTrue(os.path.exists(f3))

    def test_generate_html_structure(self):
        disk_stats = {
            "total": "1.00 TB",
            "total_bytes": 10**12,
            "used": "500.00 GB",
            "used_bytes": 5 * 10**11,
            "free": "500.00 GB",
            "free_bytes": 5 * 10**11,
            "percent_used": 50.0,
        }
        large_files = [
            {
                "name": "large_model.gguf",
                "path": "/home/user/large_model.gguf",
                "size": "4.50 GB",
                "size_bytes": 4831838208,
                "category": "AI Models & Weights",
                "badge": "badge-ai",
                "modified": "2026-08-30 12:00",
            }
        ]
        large_folders = [
            {
                "name": "Claude",
                "path": "/Users/user/Library/Application Support/Claude",
                "size": "11.40 GB",
                "size_bytes": 12240656793,
                "category": "Application Data",
                "badge": "badge-app",
            }
        ]
        top_dirs = [
            {
                "name": "workspaces",
                "path": "/home/user/workspaces",
                "size": "50.00 GB",
                "size_bytes": 53687091200,
            }
        ]
        filtered_categories = {
            "Applications & App Bundles": [
                {
                    "pattern": "/Applications",
                    "reason": "System and user application bundles.",
                }
            ],
            "Privacy & TCC Protected Directories": [
                {
                    "pattern": "{{ user_home }}/Library/Safari",
                    "reason": "Safari browser database (TCC protected).",
                }
            ],
        }

        html = generate_html(
            disk_stats=disk_stats,
            large_files=large_files,
            large_folders=large_folders,
            top_dirs=top_dirs,
            filtered_categories=filtered_categories,
            timestamp_str="2026-08-30 15:00:00",
            folder_threshold_mb=500,
            file_threshold_mb=100,
        )

        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("MacBook Storage, Upgrades &amp; Maintenance Report", html)
        self.assertIn("Large Folders Found", html)
        self.assertIn("Largest Folders on Disk (&gt;500 MB)", html)
        self.assertIn("Claude", html)
        self.assertIn("11.40 GB", html)
        self.assertIn("Application Data", html)
        self.assertIn("large_model.gguf", html)
        self.assertIn("Purposefully Filtered Locations", html)
        self.assertIn("Applications &amp; App Bundles", html)
        self.assertIn("/Applications", html)
        self.assertIn("Safari browser database", html)
        self.assertIn("group_vars/all.yml", html)
        self.assertIn("function filterFoldersTable()", html)
        self.assertIn("function sortFoldersTable(", html)
        self.assertIn("function filterFilesTable()", html)
        self.assertIn("function sortFilesTable(", html)
        self.assertIn("function filterUpgradesTable()", html)
        self.assertIn("function sortUpgradesTable(", html)
        # Modal and Copy elements
        self.assertIn('id="pathModalOverlay"', html)
        self.assertIn('id="pathModal"', html)
        self.assertIn('id="copyPathBtn"', html)
        self.assertIn('id="toastNotification"', html)
        self.assertIn("function openPathModal(", html)
        self.assertIn("function closeModal()", html)
        self.assertIn("function copyModalPath()", html)
        self.assertIn("function showToast(", html)

    def test_generate_html_path_modal_and_copy_features(self):
        disk_stats = {
            "total": "1.00 TB",
            "total_bytes": 10**12,
            "used": "500.00 GB",
            "used_bytes": 5 * 10**11,
            "free": "500.00 GB",
            "free_bytes": 5 * 10**11,
            "percent_used": 50.0,
        }
        large_files = [
            {
                "name": "model_weights.gguf",
                "path": "/Users/user/.lmstudio/models/model_weights.gguf",
                "size": "5.20 GB",
                "size_bytes": 5583457484,
                "category": "AI Models & Weights",
                "badge": "badge-ai",
                "modified": "2026-08-30 18:30",
            }
        ]
        large_folders = [
            {
                "name": "DerivedData",
                "path": "/Users/user/Library/Developer/Xcode/DerivedData",
                "size": "15.00 GB",
                "size_bytes": 16106127360,
                "category": "Development & Build",
                "badge": "badge-dev",
            }
        ]
        top_dirs = [
            {
                "name": "workspaces",
                "path": "/Users/user/workspaces",
                "size": "42.00 GB",
                "size_bytes": 45097156608,
            }
        ]

        html = generate_html(
            disk_stats=disk_stats,
            large_files=large_files,
            large_folders=large_folders,
            top_dirs=top_dirs,
            filtered_categories={},
            timestamp_str="2026-08-30 19:00:00",
        )

        # Folder attributes
        self.assertIn('data-full-path="/Users/user/Library/Developer/Xcode/DerivedData"', html)
        self.assertIn('data-name="DerivedData"', html)
        self.assertIn('data-category="Development &amp; Build"', html)
        self.assertIn('data-type="folder"', html)
        self.assertIn('class="path-copy-btn"', html)

        # File attributes
        self.assertIn('data-full-path="/Users/user/.lmstudio/models/model_weights.gguf"', html)
        self.assertIn('data-name="model_weights.gguf"', html)
        self.assertIn('data-modified="2026-08-30 18:30"', html)
        self.assertIn('data-type="file"', html)

        # Prominent directory attributes
        self.assertIn('data-full-path="/Users/user/workspaces"', html)

        # Interactive copy and modal elements
        self.assertIn('id="pathModalOverlay"', html)
        self.assertIn('id="modalPathContent"', html)
        self.assertIn('id="copyPathBtn"', html)
        self.assertIn('id="toastNotification"', html)
        self.assertIn("Escape", html)
        self.assertIn("navigator.clipboard.writeText", html)

    def test_generate_html_escaping_special_characters(self):
        disk_stats = {
            "total": "1.00 TB",
            "total_bytes": 10**12,
            "used": "500.00 GB",
            "used_bytes": 5 * 10**11,
            "free": "500.00 GB",
            "free_bytes": 5 * 10**11,
            "percent_used": 50.0,
        }
        large_files = [
            {
                "name": 'file & "name" <test>.bin',
                "path": '/Users/user/Downloads/file & "name" <test>.bin',
                "size": "2.00 GB",
                "size_bytes": 2147483648,
                "category": "Other & Misc",
                "badge": "badge-other",
                "modified": "2026-08-30 19:15",
            }
        ]
        html = generate_html(
            disk_stats=disk_stats,
            large_files=large_files,
            large_folders=[],
            top_dirs=[],
            filtered_categories={},
            timestamp_str="2026-08-30 19:00:00",
        )

        # Quotes and brackets should be HTML-escaped
        self.assertIn('data-full-path="/Users/user/Downloads/file &amp; &quot;name&quot; &lt;test&gt;.bin"', html)
        self.assertNotIn('<test>', html)


    @patch("shutil.which", return_value="/opt/homebrew/bin/brew")
    @patch("subprocess.run")
    def test_scan_brew_upgrades_parsing(self, mock_run, mock_which):
        brew_json = """
        {
            "formulae": [
                {
                    "name": "openssl@3",
                    "installed_versions": ["3.3.0"],
                    "current_version": "3.3.1",
                    "pinned": false
                }
            ],
            "casks": [
                {
                    "name": "Visual Studio Code",
                    "token": "visual-studio-code",
                    "installed_version": "1.90.0",
                    "current_version": "1.91.0"
                }
            ]
        }
        """
        mock_run.return_value = MagicMock(returncode=0, stdout=brew_json)
        upgrades = scan_brew_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 2)
        formula = next(u for u in upgrades if u["manager"] == "Homebrew Formula")
        self.assertEqual(formula["name"], "openssl@3")
        self.assertEqual(formula["installed_version"], "3.3.0")
        self.assertEqual(formula["latest_version"], "3.3.1")
        self.assertEqual(formula["action_cmd"], "brew upgrade openssl@3")

        cask = next(u for u in upgrades if u["manager"] == "Homebrew Cask")
        self.assertEqual(cask["name"], "Visual Studio Code")
        self.assertEqual(cask["installed_version"], "1.90.0")
        self.assertEqual(cask["latest_version"], "1.91.0")
        self.assertEqual(cask["action_cmd"], "brew upgrade --cask visual-studio-code")

    @patch("shutil.which", return_value="/opt/homebrew/bin/mas")
    @patch("subprocess.run")
    def test_scan_mas_upgrades_parsing(self, mock_run, mock_which):
        mas_output = "497799835  Xcode  (26.5 -> 26.6)\n803453959  Slack  (4.38.0 -> 4.39.0)\n"
        mock_run.return_value = MagicMock(returncode=0, stdout=mas_output)
        upgrades = scan_mas_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 2)
        xcode = upgrades[0]
        self.assertIn("Xcode", xcode["name"])
        self.assertEqual(xcode["manager"], "Mac App Store")
        self.assertEqual(xcode["installed_version"], "26.5")
        self.assertEqual(xcode["latest_version"], "26.6")
        self.assertEqual(xcode["action_cmd"], "mas upgrade 497799835")

    @patch("shutil.which", return_value="/usr/local/bin/npm")
    @patch("subprocess.run")
    def test_scan_npm_upgrades_parsing(self, mock_run, mock_which):
        npm_json = """
        {
            "typescript": {
                "current": "5.4.2",
                "wanted": "5.5.0",
                "latest": "5.5.0"
            }
        }
        """
        mock_run.return_value = MagicMock(returncode=0, stdout=npm_json)
        upgrades = scan_npm_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 1)
        self.assertEqual(upgrades[0]["name"], "typescript")
        self.assertEqual(upgrades[0]["manager"], "npm Global")
        self.assertEqual(upgrades[0]["installed_version"], "5.4.2")
        self.assertEqual(upgrades[0]["latest_version"], "5.5.0")
        self.assertEqual(upgrades[0]["action_cmd"], "npm update -g typescript")

    @patch("shutil.which", return_value="/usr/local/bin/pnpm")
    @patch("subprocess.run")
    def test_scan_pnpm_upgrades_parsing(self, mock_run, mock_which):
        pnpm_json = """
        {
            "prettier": {
                "current": "3.2.0",
                "wanted": "3.3.0",
                "latest": "3.3.0"
            }
        }
        """
        mock_run.return_value = MagicMock(returncode=0, stdout=pnpm_json)
        upgrades = scan_pnpm_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 1)
        self.assertEqual(upgrades[0]["name"], "prettier")
        self.assertEqual(upgrades[0]["manager"], "pnpm Global")
        self.assertEqual(upgrades[0]["installed_version"], "3.2.0")
        self.assertEqual(upgrades[0]["latest_version"], "3.3.0")

    @patch("shutil.which", return_value="/Users/user/.local/bin/pipx")
    @patch("subprocess.run")
    def test_scan_pipx_upgrades_parsing(self, mock_run, mock_which):
        def mock_subprocess_run(cmd, *args, **kwargs):
            if "list" in cmd and "--json" in cmd:
                return MagicMock(returncode=0, stdout="""
                {
                    "venvs": {
                        "ruff": {
                            "metadata": {
                                "main_package": {
                                    "package": "ruff",
                                    "package_version": "0.4.0",
                                    "pinned": false
                                }
                            }
                        }
                    }
                }
                """)
            elif "runpip" in cmd:
                return MagicMock(returncode=0, stdout="""
                [
                    {
                        "name": "ruff",
                        "version": "0.4.0",
                        "latest_version": "0.5.0"
                    }
                ]
                """)
            return MagicMock(returncode=1, stdout="")

        mock_run.side_effect = mock_subprocess_run
        upgrades = scan_pipx_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 1)
        self.assertEqual(upgrades[0]["name"], "ruff")
        self.assertEqual(upgrades[0]["manager"], "Python pipx")
        self.assertEqual(upgrades[0]["installed_version"], "0.4.0")
        self.assertEqual(upgrades[0]["latest_version"], "0.5.0")
        self.assertEqual(upgrades[0]["action_cmd"], "pipx upgrade ruff")

    @patch("os.path.exists", return_value=True)
    @patch("subprocess.run")
    def test_scan_msupdate_upgrades_parsing(self, mock_run, mock_exists):
        mock_run.return_value = MagicMock(returncode=0, stdout="Microsoft Word 16.86\nMicrosoft Excel 16.86\n")
        upgrades = scan_msupdate_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 2)
        self.assertIn("Microsoft Word", upgrades[0]["name"])
        self.assertEqual(upgrades[0]["manager"], "Microsoft AutoUpdate")

    @patch("shutil.which", return_value="/usr/sbin/softwareupdate")
    @patch("subprocess.run")
    def test_scan_system_upgrades_parsing(self, mock_run, mock_which):
        output = """Software Update found the following new or updated software:
* Command Line Tools for Xcode-16.2
\tCommand Line Tools for Xcode (16.2), 724123K [recommended]
"""
        mock_run.return_value = MagicMock(returncode=0, stdout=output, stderr="")
        upgrades = scan_system_upgrades(timeout=5)

        self.assertEqual(len(upgrades), 1)
        self.assertIn("Command Line Tools for Xcode", upgrades[0]["name"])
        self.assertEqual(upgrades[0]["manager"], "macOS Apple System")
        self.assertEqual(upgrades[0]["installed_version"], "Current OS")
        self.assertIn("16.2", upgrades[0]["latest_version"])

    def test_generate_html_with_upgrades(self):
        disk_stats = {
            "total": "1.00 TB",
            "total_bytes": 10**12,
            "used": "500.00 GB",
            "used_bytes": 5 * 10**11,
            "free": "500.00 GB",
            "free_bytes": 5 * 10**11,
            "percent_used": 50.0,
        }
        upgrades = [
            {
                "name": "Xcode (ID: 497799835)",
                "manager": "Mac App Store",
                "badge": "badge-mas",
                "installed_version": "26.5",
                "latest_version": "26.6",
                "pinned": False,
                "action_cmd": "mas upgrade 497799835",
            },
            {
                "name": "openssl@3",
                "manager": "Homebrew Formula",
                "badge": "badge-brew",
                "installed_version": "3.3.0",
                "latest_version": "3.3.1",
                "pinned": True,
                "action_cmd": "brew upgrade openssl@3",
            },
        ]
        html = generate_html(
            disk_stats=disk_stats,
            large_files=[],
            large_folders=[],
            top_dirs=[],
            filtered_categories={},
            timestamp_str="2026-08-30 18:00:00",
            upgrades=upgrades,
        )

        self.assertIn("Available Software Upgrades", html)
        self.assertIn("2 updates", html)
        self.assertIn("Xcode (ID: 497799835)", html)
        self.assertIn("badge-mas", html)
        self.assertIn("26.5", html)
        self.assertIn("26.6", html)
        self.assertIn("mas upgrade 497799835", html)
        self.assertIn("openssl@3", html)
        self.assertIn("badge-pinned", html)
        self.assertIn("brew upgrade openssl@3", html)
        self.assertIn("Total Upgrades: <strong>2</strong>", html)

    def test_generate_html_empty_upgrades(self):
        disk_stats = {
            "total": "1.00 TB",
            "total_bytes": 10**12,
            "used": "500.00 GB",
            "used_bytes": 5 * 10**11,
            "free": "500.00 GB",
            "free_bytes": 5 * 10**11,
            "percent_used": 50.0,
        }
        html = generate_html(
            disk_stats=disk_stats,
            large_files=[],
            large_folders=[],
            top_dirs=[],
            filtered_categories={},
            timestamp_str="2026-08-30 18:00:00",
            upgrades=[],
        )

        self.assertIn("0 updates", html)
        self.assertIn("All software and package managers are up to date!", html)


if __name__ == "__main__":
    unittest.main()
