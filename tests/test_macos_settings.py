#!/usr/bin/env python3
"""Tests for cli/macos_settings.py. `defaults` and `pmset` are faked; this Mac's settings are never touched."""

import os
import plistlib
import sys
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(REPO_ROOT, "cli"), REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import backup_manager as bm  # noqa: E402
import macos_settings as ms  # noqa: E402
import restore_manager as rm  # noqa: E402
from tests.test_backup import Sandbox  # noqa: E402

PMSET = """Battery Power:
 Sleep On Power Button 1
 displaysleep         {b}
 sleep                1 (sleep prevented by powerd)
 hibernatefile        /var/vm/sleepimage
AC Power:
 displaysleep         {c}
 womp                 1
"""


class TestMacosSettings(Sandbox):
    def setUp(self):
        super().setUp()
        self.domains, self.pmset, self.calls, self.broken = {}, PMSET.format(b=5, c=30), [], set()
        for p in (mock.patch.object(bm, "_run", self.run_tool), mock.patch.object(rm, "real_home", lambda: True),
                  mock.patch.object(ms.shutil, "which", lambda t: "/usr/bin/" + t)):
            p.start()
            self.addCleanup(p.stop)
        self.file = f"{self.tmp}/{ms.FILENAME}"

    def run_tool(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] == "pmset":
            return 0, self.pmset, ""
        if cmd[0] != "defaults":
            return 0, "", ""
        host = cmd[1] == "-currentHost"
        action, domain, path = cmd[2 if host else 1:]
        if domain in self.broken:
            return 1, "", "Could not read"
        if action == "import":
            with open(path, "rb") as f:
                self.domains[(domain, host)] = plistlib.load(f)
            return 0, "", ""
        if (domain, host) not in self.domains:
            return 1, "", f"Domain {domain} does not exist"
        return 0, plistlib.dumps(self.domains[(domain, host)]).decode(), ""

    def old_mac(self):
        prefs = f"{self.home}/Library/Preferences/com.apple.LaunchServices"
        os.makedirs(prefs)
        with open(f"{prefs}/com.apple.launchservices.secure.plist", "wb") as f:
            plistlib.dump({"LSHandlers": [{"LSHandlerURLScheme": "https", "LSHandlerRoleAll": "com.zz.browser"},
                                          {"LSHandlerContentType": "public.text", "LSHandlerRoleAll": "com.zz.edit"}]}, f)
        apps = [{"tile": "/Applications/A.app"}, {"tile": f"file://{self.home}/Applications/B.app/"}]
        self.domains = {
            ("com.apple.dock", False): {"tilesize": 36.0, "autohide": True, "persistent-apps": apps, "mod-count": 9},
            ("com.apple.screensaver", True): {"idleTime": 600},
            (ms.TERMINAL, False): {"Default Window Settings": "Mine", "Window Settings": {"Mine": {"Font": b"x"}},
                                   "SecureKeyboardEntry": False},
        }
        self.assertTrue(ms.capture(self.file))
        return ms.load(self.file)

    def test_capture_takes_only_known_settings(self):
        data = self.old_mac()
        self.assertEqual(data["power"], {"-b": {"displaysleep": 5, "sleep": 1}, "-c": {"displaysleep": 30, "womp": 1}})
        self.assertEqual(data["default_apps"], {"https": "com.zz.browser"})
        self.assertNotIn(b"mod-count", plistlib.dumps(data))
        self.assertNotIn(b"SecureKeyboardEntry", plistlib.dumps(data))

    def test_round_trip_keeps_the_rest_and_a_copy(self):
        data = self.old_mac()
        self.domains = {("com.apple.dock", False): {"tilesize": 64.0, "region": "US"},
                        (ms.TERMINAL, False): {"Window Settings": {"Basic": {}}}}
        dry = ms.apply_defaults(data, True, self.state_dir)
        self.assertEqual(self.domains[("com.apple.dock", False)]["tilesize"], 64.0)
        self.assertFalse(os.path.exists(self.state_dir))
        r = ms.apply_defaults(data, False, self.state_dir)
        self.assertEqual((r["failed"], r["changed"]), ([], dry["changed"]))
        dock = self.domains[("com.apple.dock", False)]
        self.assertEqual((dock["tilesize"], dock["autohide"], dock["region"]), (36.0, True, "US"))
        self.assertEqual(self.domains[("com.apple.screensaver", True)], {"idleTime": 600})
        self.assertEqual(set(self.domains[(ms.TERMINAL, False)]["Window Settings"]), {"Basic", "Mine"})
        self.assertIn(["killall", "Dock"], self.calls)
        self.assertEqual(ms.load(r["saved"])["domains"][0]["values"], {"tilesize": 64.0})
        self.assertEqual(ms.apply_defaults(data, False, self.state_dir)["changed"], [])  # again: nothing to do

    def test_unreadable_settings_are_never_replaced(self):
        data = self.old_mac()
        self.broken = {"com.apple.dock"}
        r = ms.apply_defaults(data, False, self.state_dir)
        self.assertEqual(r["failed"], ["Dock & Mission Control"])

    def test_other_user_name(self):
        data = self.old_mac()
        self.domains = {}
        with mock.patch.dict(os.environ, {"HOME": f"{self.tmp}/other"}):
            ms.apply_defaults(data, False, self.state_dir)
        self.assertEqual(self.domains[("com.apple.dock", False)]["persistent-apps"], [{"tile": "/Applications/A.app"}])

    def test_only_different_power_settings(self):
        data = self.old_mac()
        self.assertEqual(ms.power_changes(data), [])
        self.pmset = PMSET.format(b=2, c=30)
        self.assertEqual(ms.power_changes(data), [("-b", "displaysleep", "5")])
        self.pmset = "AC Power:\n displaysleep 10\n"  # a desktop Mac
        self.assertEqual(ms.power_changes(data), [("-c", "displaysleep", "30")])

    def test_restore_step(self):
        self.old_mac()
        self.domains, self.pmset = {}, PMSET.format(b=2, c=30)
        checklist, stats = [], rm._new_stats()
        text = rm.restore_macos_settings(self.tmp, False, stats, checklist)
        self.assertIn("\npower -b displaysleep 5\ndefault_app https com.zz.browser\n", text)
        self.assertNotIn("\nterminal_font M", text)  # the restored profile has its own
        self.assertIn("Quit Terminal", checklist[0])
        self.assertIn("Dock & Mission Control", stats["macos_settings"])


if __name__ == "__main__":
    unittest.main()
