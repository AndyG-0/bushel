#!/usr/bin/env python3
"""Tests for cli/doctor.py. Nothing touches the Keychain, launchctl, the network or a real home."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_backup import CLI_DIR, REPO_ROOT, Sandbox, read, write  # noqa: E402,F401

import backup_config as bc  # noqa: E402
import backup_manager as bm  # noqa: E402
import doctor  # noqa: E402

PW = "correct horse battery"
GB = 1024 ** 3


class Base(Sandbox):
    def setUp(self):
        super().setUp()
        h = self.home
        write(f"{h}/.zshrc", "x", 0o644)
        write(f"{h}/.gitconfig", "y", 0o600)
        write(f"{h}/workspaces/app/run.sh", "#!/bin/sh", 0o755)
        write(f"{h}/.ssh/id_ed25519", "PRIVATE", 0o600)
        self.patches = [
            mock.patch.object(doctor.backup_schedule, "is_installed", return_value=True),
            mock.patch.object(doctor.backup_schedule, "is_loaded", return_value=True),
            mock.patch.object(doctor.backup_schedule, "global_launcher", return_value=None),
            mock.patch.object(bm, "get_passphrase", return_value=PW),
            mock.patch.object(bm, "has_passphrase", return_value=True),
            mock.patch.object(bm, "create_secrets_image", self.fake_image),
            mock.patch.object(doctor, "open_bundle", self.fake_open),
            mock.patch.object(doctor, "check_version", lambda r: None),
            mock.patch.object(doctor, "check_signing", lambda r, online: None),
            mock.patch.object(bm, "generate_inventory", self.fake_inventory),
            # this Mac's own free space must not decide the result
            mock.patch("shutil.disk_usage", return_value=shutil._ntuple_diskusage(500 * GB, 300 * GB, 200 * GB)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.bundle_files = []
        self.open_error = None

    def fake_inventory(self, out_dir):
        write(os.path.join(out_dir, "Brewfile"), "brew 'git'\n")
        return {"manual_apps": [], "failed": []}

    def fake_image(self, entries, pw, out):
        write(out, "dmg")
        self.bundle_files = [e.rel for e in entries]
        return {"path": out, "files": len(entries), "bytes": 3, "skipped": []}

    def fake_open(self, bundle, pw):
        if self.open_error:
            raise bm.BackupError(self.open_error)
        return [{"path": p} for p in self.bundle_files], []

    def backed_up(self, **kw):
        cfg = self.config(**kw)
        bc.save_config(cfg)
        bm.run_backup(cfg)
        return cfg

    def by_id(self, res):
        return {c["id"]: c for c in res["checks"]}


class TestDoctor(Base):
    def test_healthy_backup_has_no_failures(self):
        cfg = self.backed_up()
        res = doctor.run(cfg)
        self.assertEqual([c for c in res["checks"] if c["status"] == "fail"], [])
        by = self.by_id(res)
        name = cfg["destinations"][0]["name"]
        for cid in (f"dest:{name}", f"secrets:{name}", f"restore:{name}", f"runs:{name}"):
            self.assertEqual(by[cid]["status"], "ok", by[cid])
        self.assertFalse([f for f in os.listdir(self.home) if "pre-restore" in f])

    def test_exit_codes_follow_the_worst_check(self):
        for status, code in (("ok", 0), ("warn", 1), ("fail", 2)):
            with mock.patch.object(doctor, "check_disk", lambda r, s=status: r.add("disk", "d", s, "x")), \
                    mock.patch.object(doctor, "check_prune", lambda r: None), \
                    mock.patch.object(doctor, "check_offsite", lambda r, c: None), \
                    mock.patch.object(doctor, "check_repos", lambda r, c: None), \
                    mock.patch.object(doctor, "check_undecided", lambda r, c, s: None):
                self.assertEqual(doctor.run(self.backed_up())["exit_code"], code)

    def test_wrong_passphrase_fails(self):
        cfg = self.backed_up()
        self.open_error = "it does not open with the passphrase in the Keychain"
        res = doctor.run(cfg)
        self.assertEqual(self.by_id(res)[f"secrets:{cfg['destinations'][0]['name']}"]["status"], "fail")
        self.assertEqual(res["exit_code"], 2)

    def test_unmounted_destination_fails(self):
        cfg = self.backed_up()
        with mock.patch.object(bm, "MountedDestination", side_effect=bm.DestinationUnavailable("not reachable")):
            res = doctor.run(cfg)
        c = self.by_id(res)[f"dest:{cfg['destinations'][0]['name']}"]
        self.assertEqual((c["status"], c["detail"]), ("fail", "not reachable"))

    def test_a_key_added_since_is_reported(self):
        cfg = self.backed_up()
        write(f"{self.home}/.ssh/new_key", "PRIVATE", 0o600)
        c = self.by_id(doctor.run(cfg))[f"secrets:{cfg['destinations'][0]['name']}"]
        self.assertEqual((c["status"], c["items"]), ("warn", [".ssh/new_key"]))

    def test_silent_corruption_is_found(self):
        cfg = self.backed_up()
        stored = None
        for d, _, fs in os.walk(self.dest):
            if ".zshrc" in fs:
                stored = os.path.join(d, ".zshrc")
        st = os.stat(stored)
        write(stored, "Z")
        os.utime(stored, (st.st_atime, st.st_mtime))
        c = self.by_id(doctor.run(cfg))[f"restore:{cfg['destinations'][0]['name']}"]
        self.assertEqual(c["status"], "fail")
        self.assertIn(".zshrc", c["items"][0])

    def test_old_backup_without_permissions_warns(self):
        cfg = self.backed_up()
        for d, _, fs in os.walk(self.dest):
            if bm.META_FILE in fs:
                p = os.path.join(d, bm.META_FILE)
                meta = json.loads(read(p))
                meta.pop("modes", None)
                write(p, json.dumps(meta))
        c = self.by_id(doctor.run(cfg))[f"restore:{cfg['destinations'][0]['name']}"]
        self.assertEqual(c["status"], "warn")

    def test_undecided_items_and_unreadable_locations(self):
        cfg = self.backed_up()
        name = cfg["destinations"][0]["name"]
        st = bm.load_state()
        st["undecided"] = [{"path": "big", "bytes": 5 << 30, "files": 2}]
        bm.save_state(st)
        cfg["categories"]["home"] = True
        mpath = os.path.join(bm.machine_root(self.dest, bc.resolve_machine_id(cfg)), "manifest.json")
        man = json.loads(read(mpath))
        man["categories"]["user_data"] = {"unreadable": [f"{self.home}/Pictures/x"]}
        write(mpath, json.dumps(man))
        by = self.by_id(doctor.run(cfg))
        self.assertEqual(by["home"]["status"], "warn")
        self.assertIn("big", by["home"]["items"][0])
        self.assertEqual(by[f"unreadable:{name}"]["status"], "fail")

    def test_a_crashing_check_is_a_warning(self):
        with mock.patch.object(doctor, "check_disk", side_effect=RuntimeError("boom")):
            by = self.by_id(doctor.run(self.backed_up(), destinations=False))
        self.assertEqual(by["disk"]["status"], "warn")
        self.assertIn("boom", by["disk"]["detail"])

    def test_database_folders_need_a_dump(self):
        cfg = self.backed_up()
        write(f"{self.home}/docker/pg/PG_VERSION", "17")
        cfg["categories"]["home"] = True
        self.assertIn("databases", self.by_id(doctor.run(cfg, destinations=False)))
        cfg["hooks"]["pre_backup"] = ["true"]
        self.assertNotIn("databases", self.by_id(doctor.run(cfg, destinations=False)))

    def test_print_human(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            doctor.print_human(doctor.run(self.backed_up()))
        self.assertIn("Bushel Doctor", out.getvalue())


class TestAlerts(Base):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.cfg = self.config()
        self.name = self.cfg["destinations"][0]["name"]
        self.now = datetime.now().astimezone()

    def go(self, state, hours=0):
        return doctor.alerts(self.cfg, state, now=self.now + timedelta(hours=hours),
                             send=lambda t: self.sent.append(t) or True)

    def test_once_a_day_per_issue_and_again_after_recovery(self):
        state = {"destinations": {self.name: {"status": "partial", "message": "1 location",
                                              "last_success": self.now.isoformat()}}}
        self.go(state)
        self.go(state, 2)
        self.assertEqual(len(self.sent), 1)
        self.go(state, 25)
        self.assertEqual(len(self.sent), 2)
        state["destinations"][self.name]["status"] = "ok"
        self.go(state, 26)
        self.assertEqual(state["alerts"], {})
        state["destinations"][self.name]["status"] = "failed"
        self.go(state, 27)
        self.assertEqual(len(self.sent), 3)

    def test_overdue_and_off_switch(self):
        state = {"destinations": {self.name: {"status": "unavailable", "last_success":
                                              (self.now - timedelta(days=5)).isoformat()}}}
        self.cfg["alerts"]["enabled"] = False
        self.assertEqual(self.go(state), [])
        self.cfg["alerts"]["enabled"] = True
        self.assertEqual(len(self.go(state)), 1)
        self.assertIn("no complete backup", self.sent[0])

    def test_unreachable_for_a_moment_is_not_an_alert(self):
        state = {"destinations": {self.name: {"status": "unavailable", "last_success": self.now.isoformat()}}}
        self.assertEqual(self.go(state), [])

    def test_text_is_passed_as_an_argument(self):
        with mock.patch.object(doctor.subprocess, "run") as run:
            doctor.notify('a" & do shell script "x')
        args = run.call_args[0][0]
        self.assertEqual(args[-2], 'a" & do shell script "x')
        self.assertNotIn("do shell", args[2])


class TestState(unittest.TestCase):
    def test_checkout_started_through_the_launcher_shows_installed_history(self):
        own = os.path.join(REPO_ROOT, ".bushel", "state")
        data = {"destinations": {"nas": {"last_attempt": "2026-01-01T00:00:00+00:00"}}}
        opened = mock.mock_open(read_data=json.dumps(data))
        with mock.patch.object(bm, "get_bushel_env", return_value="local"), mock.patch("builtins.open", opened):
            for value, expect in ((own, True), ("/somewhere/else", False)):
                with mock.patch.dict(os.environ, {"BUSHEL_STATE_DIR": value}):
                    self.assertEqual(bm.installed_backup_state() is not None, expect)


class TestRealBundle(unittest.TestCase):
    @unittest.skipUnless(os.path.exists("/usr/bin/hdiutil"), "macOS only")
    def test_open_bundle(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "key")
            write(src, "PRIVATE", 0o600)
            e = bm._entry_for(src, os.lstat(src), ".ssh/key")
            img = os.path.join(t, "s", "secrets-20260101-000000.dmg")
            try:
                bm.create_secrets_image([e], PW, img)
            except (bm.BackupError, subprocess.SubprocessError) as err:
                self.skipTest(str(err))
            listed, missing = doctor.open_bundle(img, PW)
            self.assertEqual(([i["path"] for i in listed], missing), ([".ssh/key"], []))
            with self.assertRaises(bm.BackupError):
                doctor.open_bundle(img, "wrong passphrase!")
            self.assertNotIn("bushel-secrets-", subprocess.run(["hdiutil", "info"], capture_output=True, text=True).stdout)


if __name__ == "__main__":
    unittest.main()
