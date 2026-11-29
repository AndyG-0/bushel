#!/usr/bin/env python3
"""
Tests for the backup & restore suite:
cli/backup_config.py, cli/ignore_rules.py, cli/backup_manager.py,
cli/backup_schedule.py, cli/restore_manager.py and the `bushel backup` CLI.

Everything runs inside a throw-away HOME / config dir / state dir with a local
folder destination. No Keychain, launchctl, hdiutil or network is touched
(except the optional DMG test, which only uses a temp folder).
"""

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import backup_config as bc  # noqa: E402
import backup_manager as bm  # noqa: E402
import backup_schedule as bs  # noqa: E402
import backup_setup as bsu  # noqa: E402
import ignore_rules as ir  # noqa: E402
import restore_manager as rm  # noqa: E402

TZ = timezone(timedelta(hours=-7))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text="x", mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


class Sandbox(unittest.TestCase):
    """Temp HOME + config + state + destination."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bushel-test-")
        self.home = os.path.join(self.tmp, "home")
        self.cfg_dir = os.path.join(self.tmp, "cfg")
        self.state_dir = os.path.join(self.tmp, "state")
        self.dest = os.path.join(self.tmp, "dest")
        os.makedirs(self.home)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "BUSHEL_CONFIG_DIR": self.cfg_dir,
                                                "BUSHEL_STATE_DIR": self.state_dir})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def config(self, only=None):
        cfg = bc.load_config()
        if only:
            cfg["categories"] = {c: c in only for c in bc.CATEGORY_IDS}
        cfg["machine_id"] = "testmac"
        cfg["paths"]["preferences_domains"] = []
        cfg["destinations"] = [bc.make_destination("local", "folder", self.dest)]
        bc.save_config(cfg)
        return bc.load_config()

    def make_tree(self):
        h = self.home
        write(f"{h}/.zshrc", "export A=1\n")
        write(f"{h}/.ssh/id_ed25519", "PRIVATE", 0o600)
        write(f"{h}/.ssh/config", "Host *\n")
        app = f"{h}/workspaces/app"
        write(f"{app}/main.py", "print(1)\n")
        write(f"{app}/run.sh", "#!/bin/sh\n", 0o755)
        write(f"{app}/.env", "TOKEN=secret\n")
        write(f"{app}/.env.example", "TOKEN=\n")
        write(f"{app}/node_modules/pkg/index.js", "x")
        write(f"{app}/logs/app.log", "log")
        write(f"{app}/.gitignore", "logs/\n*.tmp\n")
        write(f"{app}/a.tmp", "tmp")
        write(f"{app}/private/notes.txt", "keep out")
        write(f"{app}/.bushelignore", "private/\n")
        subprocess.run(["git", "init", "-q", app], check=True)
        notes = f"{h}/workspaces/notes"
        write(f"{notes}/todo.md", "- [ ] thing\n")
        write(f"{notes}/build/out.bin", "bin")
        os.symlink("todo.md", f"{notes}/link.md")


# --------------------------------------------------------------------------
class TestIgnoreRules(unittest.TestCase):
    def test_gitignore_semantics(self):
        rs = [ir.RuleSet.from_lines(["node_modules/", "*.log", "!keep.log", "/root-only", "docs/**/*.tmp"])]
        self.assertTrue(ir.is_ignored(rs, "a/node_modules", True))
        self.assertFalse(ir.is_ignored(rs, "a/node_modules", False))  # dir-only rule
        self.assertTrue(ir.is_ignored(rs, "x/y.log", False))
        self.assertFalse(ir.is_ignored(rs, "keep.log", False))  # negation, last match wins
        self.assertTrue(ir.is_ignored(rs, "root-only", False))
        self.assertFalse(ir.is_ignored(rs, "sub/root-only", False))
        self.assertTrue(ir.is_ignored(rs, "docs/a/b/c.tmp", False))
        self.assertFalse(ir.is_ignored(rs, "src/main.py", False))

    def test_matches_any(self):
        self.assertTrue(ir.matches_any(".env.local", [".env", ".env.*"]))
        self.assertFalse(ir.matches_any("env.py", [".env", ".env.*"]))


# --------------------------------------------------------------------------
class TestBackupConfig(Sandbox):
    def test_defaults_created_and_round_trip(self):
        cfg = bc.load_config()
        self.assertTrue(os.path.isfile(bc.get_config_path()))
        self.assertTrue(os.path.isfile(bc.get_excludes_path()))
        self.assertEqual(cfg["schedule"]["frequency"], "daily")
        self.assertTrue(cfg["schedule"]["catch_up"])
        self.assertTrue(cfg["workspaces"]["respect_gitignore"])
        self.assertEqual(cfg["workspaces"]["ignore_file"], ".bushelignore")
        self.assertIn("node_modules/", bc.read_excludes())
        with open(bc.get_config_path(), "rb") as f:
            self.assertEqual(tomllib.load(f)["schedule"]["hour"], 2)

    def test_multiple_destinations_and_profiles(self):
        cfg = bc.load_config()
        bc.add_destination(cfg, bc.make_destination("nas", "smb", "smb://nas.example/backup/Bushel"))
        bc.add_destination(cfg, bc.make_destination("usb", "folder", self.dest, profile="essentials"))
        bc.save_config(cfg)
        cfg = bc.load_config()
        self.assertEqual([d["name"] for d in cfg["destinations"]], ["nas", "usb"])
        self.assertIn("workspaces", bc.categories_for_destination(cfg, cfg["destinations"][0]))
        self.assertNotIn("workspaces", bc.categories_for_destination(cfg, cfg["destinations"][1]))
        with self.assertRaises(bc.ConfigError):
            bc.add_destination(cfg, bc.make_destination("nas", "folder", self.dest))
        with self.assertRaises(bc.ConfigError):
            bc.make_destination("bad", "smb", "http://nope")

    def test_invalid_config_raises(self):
        os.makedirs(self.cfg_dir)
        write(bc.get_config_path(), '[schedule]\nfrequency = "monthly"\n')
        with self.assertRaises(bc.ConfigError):
            bc.load_config()


# --------------------------------------------------------------------------
class TestSelectionAndMirror(Sandbox):
    def _plan(self, cfg, cats):
        staging = os.path.join(self.tmp, "staging")
        return bm.build_plan(cfg, cats, staging)

    def test_smart_workspace_selection(self):
        self.make_tree()
        cfg = self.config()
        plan = self._plan(cfg, ["workspaces", "secrets", "dotfiles"])
        ws = {e.rel for e in plan["categories"]["workspaces"]["entries"]}
        sec = {e.rel for e in plan["categories"]["secrets"]["entries"]}
        self.assertIn("workspaces/app/main.py", ws)
        self.assertIn("workspaces/app/.env.example", ws)
        self.assertIn("workspaces/notes/todo.md", ws)
        for bad in ("node_modules", "logs/", "a.tmp", "private/", "notes/build", "app/.env"):
            self.assertFalse([r for r in ws if bad in r and not r.endswith(".env.example")], bad)
        self.assertIn("workspaces/app/.env", sec)
        self.assertIn(".ssh/id_ed25519", sec)
        self.assertEqual({e.rel for e in plan["categories"]["dotfiles"]["entries"]}, {".zshrc"})

    def test_secrets_in_gitignored_folders(self):
        self.make_tree()
        app = f"{self.home}/workspaces/app"
        write(f"{app}/.gitignore", "private-keys/\nmyenv/\nlocked/\nnode_modules/\nprivate/\n")
        write(f"{app}/private-keys/.env", "A=1\n")
        write(f"{app}/private-keys/sub/server.pem", "PEM")
        write(f"{app}/private-keys/notes.txt", "x")
        os.symlink("notes.txt", f"{app}/private-keys/link.txt")
        write(f"{app}/private-keys/node_modules/x/.env", "A=1\n")
        write(f"{app}/private-keys/nested/.git/credentials", "x")
        write(f"{app}/node_modules/x/.env", "A=1\n")
        write(f"{app}/private/.env", "A=1\n")           # .bushelignore wins
        write(f"{app}/myenv/pyvenv.cfg", "home = /usr\n")
        write(f"{app}/myenv/lib/cacert.pem", "CA")
        write(f"{app}/locked/data/x", "x")
        write(f"{app}/locked/readable", "x")            # git only lists ignored folders it can see files in
        os.chmod(f"{app}/locked/data", 0)
        try:
            cats = self._plan(self.config(), ["workspaces", "secrets"])["categories"]
        finally:
            os.chmod(f"{app}/locked/data", 0o755)
        ws = {e.rel for e in cats["workspaces"]["entries"]}
        sec = {e.rel for e in cats["secrets"]["entries"] if e.rel.startswith("workspaces/")}
        self.assertEqual(sec, {"workspaces/app/.env", "workspaces/app/private-keys/.env",
                               "workspaces/app/private-keys/sub/server.pem"})
        self.assertFalse([r for r in ws if "private" in r or "myenv" in r or "locked" in r])
        self.assertEqual(cats["workspaces"]["unreadable"], [])

    def test_gitignore_toggle_and_excludes_file(self):
        self.make_tree()
        cfg = self.config()
        cfg["workspaces"]["respect_gitignore"] = False
        bc.write_excludes([p for p in bc.read_excludes() if p != "build/"])
        ws = {e.rel for e in self._plan(cfg, ["workspaces"])["categories"]["workspaces"]["entries"]}
        self.assertIn("workspaces/app/logs/app.log", ws)        # .gitignore not honored
        self.assertIn("workspaces/notes/build/out.bin", ws)     # removed from dependency list
        self.assertFalse([r for r in ws if "node_modules" in r])
        self.assertFalse([r for r in ws if "/private/" in r])   # .bushelignore always honored

    def test_run_mirror_history_and_verify(self):
        self.make_tree()
        cats = ["dotfiles", "workspaces"]
        cfg = self.config(only=cats)
        r = bm.run_backup(cfg)
        self.assertTrue(r["success"], r)
        root = os.path.join(self.dest, "testmac")
        self.assertTrue(os.path.isfile(f"{root}/current/workspaces/workspaces/app/main.py"))
        self.assertFalse(os.path.exists(f"{root}/current/workspaces/workspaces/app/.env"))
        self.assertFalse(os.path.exists(f"{root}/current/workspaces/workspaces/app/node_modules"))
        self.assertEqual(json.loads(read(f"{root}/manifest.json"))["machine_id"], "testmac")
        meta = json.loads(read(f"{root}/current/workspaces/{bm.META_FILE}"))
        self.assertIn("workspaces/notes/link.md", meta["symlinks"])
        self.assertIn("workspaces/app/run.sh", meta["executables"])

        r2 = bm.run_backup(cfg)
        self.assertEqual(r2["destinations"][0]["totals"]["copied"], 0)

        os.remove(f"{self.home}/workspaces/notes/todo.md")
        bm.run_backup(cfg, now=datetime.now().astimezone() + timedelta(seconds=2))
        changed = os.listdir(f"{root}/changed")
        self.assertTrue(changed)
        self.assertTrue(any("todo.md" in fs for _, _, fs in os.walk(f"{root}/changed")))
        self.assertTrue(bm.verify_destination(cfg, cfg["destinations"][0])["ok"])
        st = bm.load_state()["destinations"]["local"]
        self.assertEqual(st["status"], "ok")
        self.assertTrue(st["last_success"])

    def test_dry_run_writes_nothing(self):
        self.make_tree()
        cfg = self.config()
        bm.run_backup(cfg, categories=["dotfiles"], dry_run=True)
        self.assertFalse(os.path.exists(self.dest))

    def test_unavailable_destination(self):
        cfg = self.config()
        cfg["destinations"] = [bc.make_destination("gone", "folder", "/Volumes/__bushel_missing__/Bushel")]
        r = bm.run_backup(cfg, categories=["dotfiles"])
        self.assertFalse(r["success"])
        self.assertEqual(r["destinations"][0]["status"], "unavailable")
        self.assertFalse(bm.load_state()["destinations"]["gone"].get("last_success"))

    def test_scheduled_respects_is_due(self):
        self.make_tree()
        cfg = self.config(only=["dotfiles"])
        r = bm.run_backup(cfg, scheduled=True)
        self.assertEqual(len(r["destinations"]), 1)  # never backed up → due
        r = bm.run_backup(cfg, scheduled=True)
        self.assertEqual(r.get("message"), "Nothing due.")

    @unittest.skipUnless(shutil.which("hdiutil"), "hdiutil required")
    def test_secrets_image_requires_passphrase(self):
        self.make_tree()
        cfg = self.config()
        entries = self._plan(cfg, ["secrets"])["categories"]["secrets"]["entries"]
        out = os.path.join(self.tmp, "s.dmg")
        bm.create_secrets_image(entries, "correct horse battery", out)
        self.assertTrue(os.path.isfile(out))
        mp = os.path.join(self.tmp, "mnt")
        os.makedirs(mp)
        bad = subprocess.run(["hdiutil", "attach", "-stdinpass", "-nobrowse", "-mountpoint", mp, out],
                             input=b"wrong passphrase", capture_output=True)
        self.assertNotEqual(bad.returncode, 0)


# --------------------------------------------------------------------------
class TestSchedule(unittest.TestCase):
    def sch(self, **kw):
        base = dict(bc.DEFAULT_CONFIG["schedule"])
        base.update(kw)
        return base

    def test_is_due_table(self):
        now = datetime(2026, 11, 28, 9, 0, tzinfo=TZ)
        today2 = datetime(2026, 11, 28, 2, 30, tzinfo=TZ).isoformat()
        yday = datetime(2026, 11, 27, 2, 30, tzinfo=TZ).isoformat()
        s = self.sch()
        self.assertTrue(bs.is_due(now, s, {}))                                  # never run
        self.assertFalse(bs.is_due(now, s, {"last_success": today2}))           # done today
        self.assertTrue(bs.is_due(now, s, {"last_success": yday}))              # missed → catch up
        nc = self.sch(catch_up=False)
        self.assertFalse(bs.is_due(now, nc, {"last_success": yday}))            # outside 30 min window
        self.assertTrue(bs.is_due(datetime(2026, 11, 28, 2, 10, tzinfo=TZ), nc, {"last_success": yday}))
        self.assertFalse(bs.is_due(datetime(2026, 11, 28, 2, 10, tzinfo=TZ), nc,
                                   {"last_success": yday, "last_attempt": today2.replace("02:30", "02:05")}))

    def test_slots(self):
        sat = datetime(2026, 11, 28, 9, 0, tzinfo=TZ)  # Saturday
        self.assertEqual(bs.previous_slot(sat, self.sch(frequency="weekly", weekday=0)).day, 22)
        self.assertEqual(bs.previous_slot(sat, self.sch(frequency="hourly", minute=30)).hour, 8)
        self.assertEqual(bs.next_slot(sat, self.sch()).day, 29)

    def test_plist(self):
        pl = bs.build_plist(self.sch(frequency="weekly", weekday=3, hour=4, minute=15), launcher="/x/bushel",
                            state_dir="/s")
        self.assertEqual(pl["Label"], "io.bushel.backup")
        self.assertEqual(pl["StartCalendarInterval"], {"Minute": 15, "Hour": 4, "Weekday": 3})
        self.assertTrue(pl["RunAtLoad"])
        self.assertEqual(pl["StartInterval"], 3600)
        self.assertEqual(pl["ProgramArguments"][1:], ["backup", "run", "--scheduled"])
        self.assertEqual(pl["EnvironmentVariables"]["BUSHEL_STATE_DIR"], "/s")
        plistlib.dumps(pl)
        nc = bs.build_plist(self.sch(catch_up=False))
        self.assertFalse(nc["RunAtLoad"])
        self.assertNotIn("StartInterval", nc)


# --------------------------------------------------------------------------
class TestRestore(Sandbox):
    def test_round_trip_into_new_home(self):
        self.make_tree()
        cfg = self.config()
        self.assertTrue(bm.run_backup(cfg, categories=["dotfiles", "workspaces"])["success"])
        new_home = os.path.join(self.tmp, "newhome")
        os.makedirs(new_home)
        write(f"{new_home}/.zshrc", "# fresh mac\n")
        with mock.patch.dict(os.environ, {"HOME": new_home}):
            src = rm.resolve_source(cfg, self.dest)
            plan = rm.restore(cfg, src, categories=["dotfiles", "workspaces"], dry_run=True)
            self.assertFalse(os.path.exists(f"{new_home}/workspaces"))
            self.assertEqual(plan["steps"]["dotfiles"]["replaced"], 1)
            r = rm.restore(cfg, src, categories=["dotfiles", "workspaces"], install_software=False)
            self.assertTrue(r["success"], r)
            self.assertEqual(read(f"{new_home}/.zshrc"), "export A=1\n")
            self.assertEqual(read(f"{new_home}/.zshrc{rm.PRE_RESTORE_SUFFIX}"), "# fresh mac\n")
            self.assertTrue(os.access(f"{new_home}/workspaces/app/run.sh", os.X_OK))
            self.assertEqual(os.readlink(f"{new_home}/workspaces/notes/link.md"), "todo.md")
            again = rm.restore(cfg, src, categories=["dotfiles", "workspaces"], install_software=False)
            self.assertEqual(again["steps"]["workspaces"]["created"], 0)  # idempotent

    def test_permissions_survive_restore(self):
        write(f"{self.home}/.zsh_history", "ls\n", 0o600)
        write(f"{self.home}/.zshrc", "x\n", 0o640)
        cfg = self.config()
        bm.run_backup(cfg, categories=["dotfiles", "shell_history"])
        meta = f"{self.dest}/testmac/current/shell_history/{bm.META_FILE}"
        # what SMB does: every file looks the same at the destination
        for root, _, names in os.walk(f"{self.dest}/testmac/current"):
            for n in names:
                os.chmod(os.path.join(root, n), 0o644)
        for old_backup in (False, True):
            new_home = os.path.join(self.tmp, f"home-{old_backup}")
            os.makedirs(new_home)
            if old_backup:
                data = json.loads(read(meta))
                data.pop("modes")
                write(meta, json.dumps(data))
            with mock.patch.dict(os.environ, {"HOME": new_home}):
                rm.restore(cfg, rm.resolve_source(cfg, self.dest), categories=["dotfiles", "shell_history"])
            self.assertEqual(os.stat(f"{new_home}/.zsh_history").st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(f"{new_home}/.zshrc").st_mode & 0o777, 0o640)

    def test_bushel_settings_round_trip(self):
        cfg = self.config()
        out = os.path.join(self.tmp, "settings")
        toml = read(bc.get_config_path())
        url = "smb://{}nas.example/share"  # made-up host and passwords
        write(bc.get_config_path(), toml + f"\n# {url.format('me:hunter2@')} and {url.format('me:p@ss@')}\n")
        bm.copy_bushel_settings(out)
        saved = read(f"{out}/{bc.CONFIG_FILENAME}")
        self.assertNotIn("hunter2", saved)
        self.assertNotIn("p@ss", saved)
        self.assertIn(url.format('me@'), saved)
        with mock.patch.dict(os.environ, {"BUSHEL_CONFIG_DIR": os.path.join(self.tmp, "fresh")}):
            bc.load_config()  # a new Mac: default settings, no destinations
            rm.restore_settings(out, False, rm._new_stats(), [])
            self.assertEqual(bc.load_config()["destinations"][0]["name"], "local")
        write(bc.get_config_path(), toml)
        checklist = []
        rm.restore_settings(out, False, rm._new_stats(), checklist)
        self.assertEqual(read(bc.get_config_path()), toml)  # already configured: left alone
        self.assertTrue(os.path.exists(bc.get_config_path() + ".from-backup"))
        self.assertEqual(len(checklist), 1)

    def test_sandbox_never_imports_preferences(self):
        with mock.patch.object(rm, "real_home", return_value=False), mock.patch.object(bm, "_run") as run:
            plist = os.path.join(self.tmp, "_preferences", "com.example.app.plist")
            os.makedirs(os.path.dirname(plist))
            with open(plist, "wb") as f:
                plistlib.dump({"k": 1}, f)
            stats = rm._new_stats()
            self.assertTrue(rm._preferences_handler(False)("_preferences/com.example.app.plist", plist, stats))
            run.assert_not_called()


# --------------------------------------------------------------------------
class ScriptedIO:
    def __init__(self, answers, secrets=()):
        self.answers, self.secrets, self.out = list(answers), list(secrets), []

    def say(self, msg=""):
        self.out.append(msg)

    def ask(self, prompt, default=""):
        a = self.answers.pop(0)
        return a or default

    def yes(self, prompt, default=True):
        a = self.answers.pop(0)
        return default if not a else a.startswith("y")

    def secret(self, prompt):
        return self.secrets.pop(0)


@mock.patch.object(bs, "is_loaded", return_value=False)
@mock.patch.object(bm, "has_passphrase", return_value=False)
class TestSetupWizard(Sandbox):
    DOTFILES_ONLY = {c: c == "dotfiles" for c in bc.CATEGORY_IDS}

    def dest_spec(self):
        return {"kind": "folder", "name": "local", "target": self.dest}

    def test_checklist_progression(self, _pw, loaded):
        cl = bsu.setup_checklist()
        self.assertFalse(cl["complete"])
        self.assertEqual(cl["next_step"], "Choose where backups go")
        with mock.patch.object(bm, "set_passphrase") as setpw:
            bsu.apply_setup({"destinations": [self.dest_spec()], "categories": self.DOTFILES_ONLY,
                             "disable_secrets": True})
        setpw.assert_not_called()
        self.assertEqual(bsu.setup_checklist()["next_step"], "Test the destination")
        self.assertTrue(bsu.test_destination(bc.get_destination(bc.load_config(), "local"))["ok"])
        self.assertEqual(bsu.setup_checklist()["next_step"], "Install the schedule")
        loaded.return_value = True
        self.assertEqual(bsu.setup_checklist()["next_step"], "Run the first backup")
        write(f"{self.home}/.zshrc", "x")
        self.assertTrue(bm.run_backup(progress=None)["success"])
        cl = bsu.setup_checklist()
        self.assertTrue(cl["complete"], cl)
        self.assertFalse(next(s for s in cl["steps"] if s["id"] == "audit")["done"])

    def test_apply_setup_is_atomic(self, _pw, _loaded):
        bc.load_config()  # creates the default file
        before = read(bc.get_config_path())
        with mock.patch.object(bm, "set_passphrase") as setpw:
            with self.assertRaises(bsu.SetupError):
                bsu.apply_setup({"destinations": [self.dest_spec()], "passphrase": "long-enough-pass",
                                 "schedule": {"time": "99:99"}})
            with self.assertRaises(bsu.SetupError):
                bsu.apply_setup({"destinations": [self.dest_spec()], "passphrase": "short"})
            with self.assertRaises(bsu.SetupError):
                bsu.apply_setup({"destinations": [{"kind": "smb", "target": "ftp://nas"}]})
            with self.assertRaises(bsu.SetupError):
                bsu.apply_setup({})
            setpw.assert_not_called()
        self.assertEqual(before, read(bc.get_config_path()))
        self.assertEqual(bc.load_config()["destinations"], [])

    def test_apply_setup_saves_everything(self, _pw, _loaded):
        with mock.patch.object(bm, "set_passphrase") as setpw, mock.patch.object(bs, "install") as inst:
            res = bsu.apply_setup({"destinations": [self.dest_spec(), {"kind": "folder", "name": "local",
                                                                       "target": self.dest + "2"}],
                                   "passphrase": "correct horse battery", "categories": {"user_data": False},
                                   "workspaces": {"roots": ["~/code"], "respect_gitignore": False},
                                   "schedule": {"frequency": "weekly", "time": "3am", "weekday": "fri"}})
        setpw.assert_called_once_with("bushel-backup", "correct horse battery")
        inst.assert_not_called()  # sandboxed HOME never touches LaunchAgents
        self.assertTrue(any("Sandboxed" in w for w in res["warnings"]))
        cfg = bc.load_config()
        self.assertEqual([d["path"] for d in cfg["destinations"]], [self.dest + "2"])  # same name → replaced
        self.assertEqual((cfg["schedule"]["frequency"], cfg["schedule"]["hour"], cfg["schedule"]["weekday"]),
                         ("weekly", 3, 5))
        self.assertEqual((cfg["workspaces"]["roots"], cfg["categories"]["user_data"]), (["~/code"], False))

    def test_interactive_wizard(self, _pw, _loaded):
        write(f"{self.home}/.zshrc", "x")
        io = ScriptedIO(
            ["", "folder", self.dest, "", "", "", "",              # dest + test + no more
             "n", "n", "y", "n", "y", "n", "n", "n",               # categories: dotfiles + secrets
             "", "n", "y",                                         # set passphrase now (retry), no disable
             "weekly", "", "sat", "n",                             # schedule
             "", "full"],                                          # no audit, full first backup
            secrets=["short", "long-passphrase-1", "different-pass", "long-passphrase-1", "long-passphrase-1"])
        with mock.patch.object(bm, "set_passphrase") as setpw, mock.patch.object(bm, "get_passphrase",
                                                                                 return_value=None):
            out = bsu.run_interactive(io)
        setpw.assert_called_once()
        self.assertIn("   ❌ Too short.", io.out)
        self.assertIn("   ❌ Passphrases don't match.", io.out)
        cfg = bc.load_config()
        self.assertEqual((cfg["schedule"]["frequency"], cfg["schedule"]["weekday"], cfg["schedule"]["catch_up"]),
                         ("weekly", 6, False))
        self.assertTrue(out["backup"]["dry_run"] is False)
        self.assertEqual(out["backup"]["destinations"][0]["name"], "local")

    def test_wizard_explains_gitignore(self, _pw, _loaded):
        # Destination, keep all categories, photos, workspace roots; answers run out at the .gitignore question.
        io = ScriptedIO(["", "folder", self.dest, "", "", "", "", "", "", ""])
        with self.assertRaises(IndexError):
            bsu.run_interactive(io)
        self.assertEqual(io.out[-1], f"   .gitignore: {bc.GITIGNORE_HELP}")

    def test_interactive_wizard_requires_a_destination(self, _pw, _loaded):
        io = ScriptedIO(["n"])
        self.assertTrue(bsu.run_interactive(io)["cancelled"])
        self.assertFalse(os.path.exists(os.path.join(self.dest)))

    def test_smb_test_announces_and_mounts_once(self, _pw, _loaded):
        share = os.path.join(self.tmp, "share")
        write(f"{share}/Bushel/mac1/manifest.json", "{}")
        dest = bsu.build_destination({"kind": "smb", "target": "smb://nas.example/share/Bushel"})
        notes = []
        with mock.patch.object(bm, "find_smb_mount", return_value=None), \
                mock.patch.object(bm, "host_reachable", return_value=True), \
                mock.patch.object(bm, "_run", return_value=(0, "", "")), \
                mock.patch.object(bm, "mount_smb", return_value=share) as mnt:
            r = bsu.test_destination(dest, notify=notes.append, scan=True)
        self.assertTrue(r["ok"], r)
        mnt.assert_called_once()
        self.assertEqual(mnt.call_args.args[1], bm.SMB_MOUNT_TIMEOUT_PROMPT)
        self.assertEqual([m["machine_id"] for m in r["machines"]], ["mac1"])
        self.assertIn("sign in", " ".join(notes))

    def test_schedule_waits_for_first_slot_after_install(self, _pw, _loaded):
        now = datetime(2026, 11, 28, 18, 0, tzinfo=TZ)
        sch = dict(bc.load_config()["schedule"], frequency="daily", hour=2, minute=0, catch_up=True)
        installed = now.isoformat()
        self.assertFalse(bs.is_due(now, sch, {}, installed))  # RunAtLoad right after setup
        self.assertTrue(bs.is_due(now + timedelta(hours=9), sch, {}, installed))
        self.assertTrue(bs.is_due(now, sch, {"last_attempt": installed}, installed))  # failed → retried
        self.assertTrue(bs.is_due(now, sch, {"last_success": "2026-11-26T02:00:00-07:00"}, installed))
        pl = bs.build_plist(sch)
        self.assertNotIn("LowPriorityIO", pl)
        self.assertNotIn("ProcessType", pl)

    def test_wizard_survives_a_running_backup(self, _pw, _loaded):
        io = ScriptedIO(["", "folder", self.dest, "", "", "n", "", "n", "n", "y", "n", "n", "n", "n", "n",
                         "", "", "", "", "full"])
        with bm.RunLock():
            out = bsu.run_interactive(io)
        self.assertTrue(out["backup"]["busy"])
        self.assertIn("local", [d["name"] for d in bc.load_config()["destinations"]])

    def test_network_volume_denial_is_explained(self, _pw, _loaded):
        dest = bsu.build_destination({"kind": "smb", "target": "smb://nas.example/share"})
        notes = []
        with mock.patch.object(bm, "test_destination",
                               return_value={"name": "nas", "ok": False, "message": "Operation not permitted"}):
            r = bsu.test_destination(dest, notify=notes.append)
        self.assertIn("Network Volumes", r["message"])
        self.assertIn("network volume", notes[0])

    def test_smb_ip_hosts_match_exactly(self, _pw, _loaded):
        mounts = [("192.0.2.5", "backups", "/m/ip"), ("nas.example", "backups", "/m/nas")]
        with mock.patch.object(bm, "smb_mounts", return_value=mounts):
            find = lambda h: bm.find_smb_mount(bm.parse_smb_url(f"smb://{h}/Backups/mac"))  # noqa: E731
            self.assertEqual(find("192.0.2.5"), "/m/ip")
            self.assertIsNone(find("192.0.2.99"))
            self.assertEqual(find("nas"), "/m/nas")

    def test_smb_mount_timeout_is_explained(self, _pw, _loaded):
        with mock.patch.object(bm, "_run", return_value=(124, "", "timed out")):
            with self.assertRaisesRegex(bm.DestinationUnavailable, "behind other windows"):
                bm.mount_smb(bm.parse_smb_url("smb://nas.example/share"))

    def test_launcher_prefers_global_install(self, _pw, _loaded):
        self.assertEqual(bs.bushel_launcher(), os.path.join(bs.WORKSPACE_DIR, "bushel"))
        write(f"{self.home}/.local/bin/bushel", "#!/bin/sh\n", 0o755)
        self.assertEqual(bs.bushel_launcher(), os.path.join(bs.WORKSPACE_DIR, "bushel"))  # channel lacks backup
        write(f"{self.home}/.local/share/bushel/channels/stable/cli/backup_manager.py", "")
        self.assertEqual(bs.bushel_launcher(), f"{self.home}/.local/bin/bushel")


# --------------------------------------------------------------------------
class TestUnreadableAndPriority(Sandbox):
    def setUp(self):
        super().setUp()
        self.lib = f"{self.home}/Pictures/Library"
        write(f"{self.lib}/a.jpg", "photo")
        write(f"{self.home}/Pictures/b.jpg", "plain")
        self.cfg = self.config(only=["user_data"])
        self.mirror = f"{self.dest}/testmac/current/user_data/Pictures"

    def tearDown(self):
        os.chmod(self.lib, 0o755)
        super().tearDown()

    def test_unreadable_folder_is_reported_and_earlier_copy_kept(self):
        self.assertTrue(bm.run_backup(self.cfg)["success"])
        ok = bm.load_state()["destinations"]["local"]["last_success"]
        os.chmod(self.lib, 0)
        os.remove(f"{self.home}/Pictures/b.jpg")  # a real deletion still propagates
        r = bm.run_backup(self.cfg)
        self.assertFalse(r["success"])
        self.assertEqual(r["destinations"][0]["status"], "partial")
        self.assertIn("could not be read", r["destinations"][0]["message"])
        self.assertTrue(os.path.isfile(f"{self.mirror}/Library/a.jpg"))
        self.assertFalse(os.path.exists(f"{self.mirror}/b.jpg"))
        st = bm.load_state()["destinations"]["local"]
        self.assertEqual(st["last_success"], ok)
        v = bm.verify_destination(self.cfg, self.cfg["destinations"][0])
        self.assertFalse(v["ok"])
        self.assertEqual((v["drift"], v["unreadable"]), (0, 1))
        self.assertTrue(bm.audit(self.cfg)["unreadable"])

    def test_first_run_with_unreadable_folder_is_not_a_success(self):
        os.chmod(self.lib, 0)
        bm.run_backup(self.cfg)
        st = bm.load_state()["destinations"]["local"]
        self.assertFalse(st.get("last_success"))
        now = bm.parse_iso(st["last_finished"])
        self.assertFalse(bs.is_due(now, self.cfg["schedule"], st))  # no hourly retry loop
        self.assertTrue(bs.is_due(now + timedelta(days=1), self.cfg["schedule"], st))

    def test_excluded_unreadable_folder_is_fine(self):
        self.cfg["paths"]["exclude"].append("Pictures/Library")
        os.chmod(self.lib, 0)
        self.assertTrue(bm.run_backup(self.cfg)["success"])

    def test_unreadable_glob_parent_is_reported(self):
        os.chmod(self.lib, 0)
        problems = []
        bm.expand_items(["Pictures/Library/*.jpg", "Pictures/Library/a.jpg", "Nope/*.x"], problems)
        self.assertEqual({p["rel"] for p in problems}, {"Pictures/Library", "Pictures/Library/a.jpg"})

    def test_failed_copy_keeps_the_good_copy(self):
        bm.run_backup(self.cfg)
        src = f"{self.home}/Pictures/b.jpg"
        write(src, "changed content", 0)
        bm.run_backup(self.cfg)
        self.assertEqual(read(f"{self.mirror}/b.jpg"), "plain")

    def test_photos_skip_is_explicit_and_keeps_earlier_copies(self):
        lib = f"{self.home}/Pictures/P.photoslibrary"
        write(f"{lib}/originals/0/x.heic", "img")
        r = bm.run_backup(self.cfg)  # default: included
        copy = f"{self.mirror}/P.photoslibrary/originals/0/x.heic"
        self.assertTrue(os.path.isfile(copy))
        self.assertIn("1 original file(s)", str(r["destinations"][0]["categories"]["user_data"]["notes"]))
        bc.apply_photos(self.cfg, "skip")
        os.chmod(lib, 0)  # a skipped library need not be readable
        try:
            r = bm.run_backup(self.cfg)
        finally:
            os.chmod(lib, 0o755)
        self.assertTrue(r["success"])
        self.assertIn("skipped by choice", str(r["destinations"][0]["categories"]["user_data"]["notes"]))
        self.assertTrue(os.path.isfile(copy))
        self.assertTrue(bm.verify_destination(self.cfg, self.cfg["destinations"][0])["ok"])
        with self.assertRaises(bc.ConfigError):
            bc.apply_photos(self.cfg, "maybe")

    def test_photos_restore_never_merges_into_existing_library(self):
        lib = f"{self.home}/Pictures/P.photoslibrary"
        write(f"{lib}/database/Photos.sqlite", "old")
        bm.run_backup(self.cfg)
        write(f"{lib}/database/Photos.sqlite", "new mac")
        out = f"{self.home}/Pictures/P (Bushel restore).photoslibrary"
        rm.restore(self.cfg, self.cfg["destinations"][0], categories=["user_data"], dry_run=True)
        self.assertFalse(os.path.exists(out))
        rm.restore(self.cfg, self.cfg["destinations"][0], categories=["user_data"])
        self.assertEqual(read(f"{lib}/database/Photos.sqlite"), "new mac")
        self.assertEqual(read(f"{out}/database/Photos.sqlite"), "old")
        self.assertEqual(os.listdir(out), ["database"])  # no marker left behind
        write(f"{out}/database/Photos.sqlite", "in use")
        rm.restore(self.cfg, self.cfg["destinations"][0], categories=["user_data"])
        self.assertEqual(read(f"{out}/database/Photos.sqlite"), "in use")

    def test_incremental_when_rename_resets_mtime(self):
        real = os.replace

        def smb_like(a, b):
            real(a, b)
            os.utime(b)  # some SMB servers do this

        os.utime(f"{self.lib}/a.jpg", (1e9, 1e9))
        with mock.patch.object(bm.os, "replace", smb_like):
            bm.run_backup(self.cfg)
            r = bm.run_backup(self.cfg)
        self.assertEqual(r["destinations"][0]["categories"]["user_data"]["copied"], 0)

    def test_priority_choice(self):
        w = bm.wants_low_priority
        self.assertFalse(w("low", False, False))            # manual
        self.assertFalse(w("auto", True, True))             # first
        self.assertTrue(w("auto", True, False, 5, 100))     # routine
        self.assertFalse(w("auto", True, False, 5000, 100))
        self.assertFalse(w("auto", True, False, 1, 1 << 40))
        self.assertTrue(w("low", True, True, 5000))
        self.assertFalse(w("normal", True, False))
        with self.assertRaises(bc.ConfigError):
            bc.apply_schedule(self.cfg, priority="turbo")

    def test_scheduled_run_lowers_and_restores_priority(self):
        with mock.patch.object(bm, "set_low_priority") as m, mock.patch.object(bs, "is_due", return_value=True):
            bm.run_backup(self.cfg)
            m.assert_not_called()
            bm.run_backup(self.cfg, scheduled=True)
        self.assertEqual([c.args[0] for c in m.call_args_list], [True, False])


class TestBackupCLI(Sandbox):
    def cli(self, *args, stdin=None):
        return subprocess.run([os.path.join(REPO_ROOT, "bushel"), *args], capture_output=True, text=True,
                              input=stdin, env=dict(os.environ), timeout=120)

    def test_commands(self):
        r = self.cli("backup", "dest", "add", "local", "--type", "folder", "--path", self.dest)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("backup", "dest", "--json")
        self.assertEqual(json.loads(r.stdout)[0]["name"], "local")
        self.assertEqual(self.cli("backup", "category", "disable", "user_data").returncode, 0)
        rows = json.loads(self.cli("backup", "category", "--json").stdout)
        self.assertFalse(next(x for x in rows if x["id"] == "user_data")["enabled"])
        self.assertEqual(self.cli("backup", "excludes", "add", "*.bigcache").returncode, 0)
        self.assertIn("*.bigcache", self.cli("backup", "excludes", "--plain").stdout.split())
        with mock.patch.dict(os.environ, {"BUSHEL_OUTPUT": "human"}):
            r = self.cli("backup", "workspaces", "--gitignore", "off")
        self.assertEqual(r.returncode, 0)
        self.assertIn(bc.GITIGNORE_HELP, r.stdout)
        self.assertFalse(bc.load_config()["workspaces"]["respect_gitignore"])
        self.assertEqual(self.cli("backup", "category", "enable", "bogus").returncode, 2)
        self.assertEqual(self.cli("backup", "dest", "add", "x", "--type", "smb", "--url", "ftp://x").returncode, 2)
        write(f"{self.home}/.zshrc", "x")
        r = self.cli("backup", "run", "--category", "dotfiles", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["success"])
        s = json.loads(self.cli("backup", "status", "--json").stdout)
        self.assertEqual(s["destinations"][0]["status"], "ok")

    def test_setup_command(self):
        self.assertEqual(self.cli("backup", "setup", "--status").returncode, 1)
        self.assertEqual(self.cli("backup", "setup").returncode, 2)  # no TTY → usage error
        bad = self.cli("backup", "setup", "-y", "--dest-type", "smb", "--url", "ftp://nas")
        self.assertEqual(bad.returncode, 2, bad.stderr)
        self.assertEqual(self.cli("backup", "setup", "-y", "--time", "25:00", "--dest-type", "folder",
                                  "--path", self.dest).returncode, 2)
        self.assertEqual(bc.load_config()["destinations"], [])
        cfg = bc.load_config()
        cfg["categories"] = {c: c == "dotfiles" for c in bc.CATEGORY_IDS}
        bc.save_config(cfg)
        write(f"{self.home}/.zshrc", "x")
        r = self.cli("backup", "setup", "-y", "--dest-type", "folder", "--path", self.dest, "--test",
                     "--time", "9pm", "--run", "full", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["applied"]["destinations"], ["local"])
        self.assertTrue(out["backup"]["success"])
        steps = {s["id"]: s["done"] for s in out["checklist"]["steps"]}
        self.assertTrue(steps["destination"] and steps["reachable"] and steps["first_backup"])
        self.assertEqual(bc.load_config()["schedule"]["hour"], 21)


if __name__ == "__main__":
    unittest.main()
