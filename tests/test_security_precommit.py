#!/usr/bin/env python3
"""
Unit tests for scripts/check_sensitive.py (Pre-commit secret, personal path, and temp file scanner)
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from scripts.check_sensitive import (
    is_forbidden_filename,
    scan_text_content,
    main as check_sensitive_main,
)


class TestSecurityPrecommit(unittest.TestCase):
    def test_forbidden_filenames_detected(self):
        self.assertIsNotNone(is_forbidden_filename(".env"))
        self.assertIsNotNone(is_forbidden_filename(".env.local"))
        self.assertIsNotNone(is_forbidden_filename("certs/server.pem"))
        self.assertIsNotNone(is_forbidden_filename("id_rsa"))
        self.assertIsNotNone(is_forbidden_filename("debug.log"))
        self.assertIsNotNone(is_forbidden_filename("reports/latest.html"))
        self.assertIsNotNone(is_forbidden_filename(".DS_Store"))
        self.assertIsNotNone(is_forbidden_filename("cli/__pycache__/main.cpython-314.pyc"))

        # Allowed files
        self.assertIsNone(is_forbidden_filename("cli/main.py"))
        self.assertIsNone(is_forbidden_filename("reports/.gitkeep"))
        self.assertIsNone(is_forbidden_filename("channels/index.html"))

    def test_secret_patterns_detected(self):
        # Private key
        header = "-----BEGIN RSA " + "PRIVATE KEY-----"
        findings = scan_text_content(header, "key.txt")
        self.assertTrue(any("Private Key" in f["rule"] for f in findings))

        # GitHub token
        gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        findings = scan_text_content(f"token = {gh_tok}", "config.py")
        self.assertTrue(any("GitHub" in f["rule"] for f in findings))

        # AWS key
        aws_key = "AKIA" + "1234567890ABCDEF"
        findings = scan_text_content(aws_key, "aws.py")
        self.assertTrue(any("AWS" in f["rule"] for f in findings))

        # Hardcoded local macOS user path
        user_path = "/" + "Users/johndoe/workspaces/secret"
        findings = scan_text_content(user_path, "doc.md")
        self.assertTrue(any("Hardcoded Local macOS User Path" in f["rule"] for f in findings))

        # Allowed placeholder /Users/user/ in tests
        allowed_path = "/" + "Users/user/Downloads/test.dmg"
        self.assertEqual(scan_text_content(allowed_path, "test.py"), [])

    def test_personal_network_details_detected(self):
        def rules(text):
            return {f["rule"] for f in scan_text_content(text, "doc.md", denylist=[])}

        self.assertTrue(rules("contact " + "jane.doe" + "@" + "gmail.com"))
        self.assertTrue(rules("jane" + "@" + "github.com"))
        self.assertTrue(rules("noreply" + "@" + "github.com.evil.test"))
        self.assertTrue(rules("server at " + "192.168." + "1.20"))
        self.assertTrue(rules("ssh " + "janes-mbp" + ".local"))
        self.assertTrue(rules("smb://" + "synology-ds" + "/share"))
        # Placeholders stay allowed
        for ok in ("user@example.com", "smb://nas.example/backup/Bushel", "smb://<host>/<share>",
                   "smb://host/share/Bushel", "cp .env.local .env", "noreply@anthropic.com",
                   "noreply@github.com"):
            self.assertEqual(rules(ok), set(), ok)

    def test_denylist_terms_detected(self):
        term = "zq" + "personalterm"
        findings = scan_text_content(f"hello {term.upper()} world", "doc.md", denylist=[term])
        self.assertTrue(findings)
        self.assertEqual(scan_text_content("hello world", "doc.md", denylist=[term]), [])

    def test_repository_clean_scan(self):
        rc = check_sensitive_main(["--all"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
