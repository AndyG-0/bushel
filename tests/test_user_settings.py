#!/usr/bin/env python3
"""User settings kept outside the release, and updates that no longer get stuck."""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import channel_manager as cm  # noqa: E402
import user_settings as us  # noqa: E402

BASE = """---
release_channel: "stable"            # a comment
channels_manifest_url: "https://andyg-0.github.io/bushel/channels.json"
schedule_auto_pull: true
schedule_daily_hour: 9   # hour
optional_packages_enabled:
  - iterm2
  - copyq
other: 1
"""


def git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    res = subprocess.run(
        ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        capture_output=True, text=True, env=env)
    if res.returncode:
        raise AssertionError(res.stderr)
    return res.stdout


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = os.path.realpath(self.td.name)
        self.settings = os.path.join(self.dir, "cfg", "settings.yml")
        p = patch.dict(os.environ, {"BUSHEL_SETTINGS_FILE": self.settings, "BUSHEL_SHARE_DIR": self.dir})
        p.start()
        self.addCleanup(p.stop)


class TestSettingsFile(SettingsCase):
    def test_parse(self):
        v = us.parse(BASE + "quoted: 'a # b'\nempty: []\n")
        self.assertEqual(v["release_channel"], "stable")
        self.assertIs(v["schedule_auto_pull"], True)
        self.assertEqual(v["schedule_daily_hour"], 9)
        self.assertEqual(v["optional_packages_enabled"], ["iterm2", "copyq"])
        self.assertEqual(v["quoted"], "a # b")
        self.assertEqual(v["empty"], [])

    def test_apply_keeps_other_lines_and_round_trips(self):
        new = {"schedule_daily_hour": 14, "optional_packages_enabled": ["kitty"], "added": "it's \\ odd"}
        text = us.apply(BASE, new)
        self.assertIn("schedule_daily_hour: 14   # hour", text)
        self.assertNotIn("copyq", text)
        self.assertIn("other: 1", text)
        self.assertEqual(us.parse(us.apply(text, {"optional_packages_enabled": []}))["optional_packages_enabled"], [])
        v = us.parse(text)
        self.assertEqual(v["schedule_daily_hour"], 14)
        self.assertEqual(v["optional_packages_enabled"], ["kitty"])

    def test_saving_never_touches_the_release_defaults(self):
        before = open(us.DEFAULTS_FILE, encoding="utf-8").read()
        us.save({"schedule_auto_pull": False, "brew_autoupdate_interval": None})
        self.assertIs(us.load()["schedule_auto_pull"], False)
        self.assertNotIn("brew_autoupdate_interval", us.user_values())
        self.assertEqual(open(us.DEFAULTS_FILE, encoding="utf-8").read(), before)
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.settings))], ["settings.yml"])

    def test_migration_drops_old_update_urls_and_never_overrides_existing_settings(self):
        us.save({"schedule_daily_hour": 7})
        live = (BASE.replace("schedule_auto_pull: true", "schedule_auto_pull: false")
                .replace("schedule_daily_hour: 9", "schedule_daily_hour: 22")
                .replace("andyg-0.github.io", "old.example.org"))
        self.assertEqual(us.migrate(live, BASE), {"schedule_auto_pull": False})
        self.assertEqual(us.user_values(), {"schedule_daily_hour": 7, "schedule_auto_pull": False})


class TestSync(SettingsCase):
    """A real repository with a v2 tag to update to."""

    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.dir, "origin")
        self.repo = os.path.join(self.dir, "channels", "stable")
        os.makedirs(os.path.join(self.origin, "group_vars"))
        git(self.origin, "init", "-q", "-b", "main")
        self.write(self.origin, "group_vars/all.yml", BASE)
        self.write(self.origin, "code.py", "one\n")
        git(self.origin, "add", ".")
        git(self.origin, "commit", "-qm", "one")
        git(self.origin, "clone", "-q", self.origin, self.repo)
        self.write(self.origin, "code.py", "two\n")
        self.write(self.origin, "group_vars/all.yml", BASE + "new_default: 5\n")
        git(self.origin, "commit", "-qam", "two")
        git(self.origin, "tag", "v2")
        manifest = {"_source": "test", "channels": {"stable": {"tag": "v2"}}}
        for p in (patch.dict(os.environ, {"BUSHEL_ENV": "global"}),
                  patch.object(cm, "fetch_channels_manifest", lambda *a, **k: manifest)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, repo, rel, text):
        with open(os.path.join(repo, rel), "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, rel):
        with open(os.path.join(self.repo, rel), encoding="utf-8") as f:
            return f.read()

    def test_settings_edited_in_the_release_move_out_and_the_update_goes_through(self):
        self.write(self.repo, "group_vars/all.yml", BASE.replace("schedule_daily_hour: 9", "schedule_daily_hour: 6"))
        res = cm.sync_channel()
        self.assertTrue(res["synced"], res)
        self.assertIsNone(res["error"])
        self.assertEqual(self.read("code.py"), "two\n")
        self.assertIn("new_default", self.read("group_vars/all.yml"))
        self.assertEqual(us.user_values(), {"schedule_daily_hour": 6})
        kept = [f for f in os.listdir(os.path.dirname(self.settings)) if f.startswith("all.yml.before-update")]
        self.assertEqual(len(kept), 1)
        us.save({"schedule_auto_pull": False})
        self.assertTrue(cm.sync_channel()["synced"])

    def test_local_code_changes_are_reported_not_overwritten(self):
        self.write(self.repo, "code.py", "mine\n")
        res = cm.sync_channel()
        self.assertFalse(res["synced"])
        self.assertIn("code.py", res["error"])
        self.assertEqual(self.read("code.py"), "mine\n")

    def test_untracked_files_do_not_block(self):
        self.write(self.repo, "note.txt", "x")
        self.assertTrue(cm.sync_channel()["synced"])

    def test_unreachable_origin_is_a_failure(self):
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.dir, "gone"))
        res = cm.sync_channel()
        self.assertFalse(res["synced"])
        self.assertIn("fetch", res["error"])


if __name__ == "__main__":
    unittest.main()
