#!/usr/bin/env python3
"""
Tests for cli/restore_scripts.py and the restore steps that use it.

The generated scripts run with a temp HOME and fake brew, launchctl, crontab, nvm and sdk
that only write to a log. The Homebrew catalogue is a small made-up list.
"""

import contextlib
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import restore_manager as rm  # noqa: E402
import restore_scripts as rs  # noqa: E402


def cask(token, name=None, app=None, ids=(), target=None, delete=None, disabled=False):
    arts = [{"zap": [{"trash": [f"~/Library/Preferences/{i}.plist" for i in ids]}]}]
    if app:
        arts.append({"app": [app], "target": f"/Applications/{target or app}"})
    if delete:
        arts.append({"uninstall": [{"delete": delete}]})
    return {"token": token, "name": [name or token], "desc": f"About {token}", "artifacts": arts, "disabled": disabled}


CATALOG = [
    cask("zz-editor", "ZZ Editor", "ZZ Editor.app", ["com.zz.editor"]),
    cask("zz-editor@beta", "ZZ Editor", "ZZ Editor.app", ["com.zz.editor"]),
    cask("spaces", "Spaces", "Spaces.app", ["com.other.spaces"]),
    cask("acme-spaces", "Acme Spaces", None, ["com.acme.spaces"]),
    cask("zz-meet", "ZZ", None, delete=["/Applications/zz.us.app", "/Library/zz"]),
    cask("suite", "Suite", None, ["com.ms.word"], delete=["/Applications/ZZ Word.app"]),
    cask("zz-word", "ZZ Word", None, ["com.ms.word"]),
    cask("twin-a", "Twin", "Twin.app"), cask("twin-b", "Twin", "Twin.app"),
    cask("gone", "Gone", "Gone.app", disabled=True),
    cask("renamed", "Renamed", "Raw.app", target="Nice Name.app"),
    cask("launcher", "Launcher", "Launcher 6.app", ["com.zz.launcher"]),
]


class TestMatching(unittest.TestCase):
    def match(self, name, bundle_id=""):
        brew, hand = rs.match_apps([{"name": name, "bundle_id": bundle_id, "version": "1"}], CATALOG)
        return brew[0]["cask"] if brew else hand[0]["maybe"]

    def test_clear_matches(self):
        self.assertEqual(self.match("ZZ Editor", "com.zz.editor"), "zz-editor")  # not the beta
        self.assertEqual(self.match("zz.us"), "zz-meet")  # installed by a .pkg
        self.assertEqual(self.match("ZZ Word", "com.ms.Word"), "zz-word")  # not the whole suite
        self.assertEqual(self.match("Nice Name"), "renamed")
        self.assertEqual(self.match("Launcher 5", "com.zz.launcher"), "launcher")

    def test_doubtful_matches_are_only_suggested(self):
        self.assertEqual(self.match("Twin"), ["twin-a", "twin-b"])
        self.assertEqual(self.match("Spaces", "com.acme.spaces"), ["acme-spaces"])  # same name, other vendor
        self.assertEqual(self.match("Acme Spaces"), ["acme-spaces"])  # the name alone proves little
        self.assertEqual(self.match("Raw"), [])
        self.assertEqual(self.match("Gone"), [])
        self.assertEqual(self.match("Unknown", "com.nobody.x"), [])

    def test_without_a_catalogue_everything_is_by_hand(self):
        brew, hand = rs.match_apps([{"name": "ZZ Editor"}], None)
        self.assertEqual((brew, hand), ([], [{"name": "ZZ Editor", "version": "", "maybe": []}]))

    def test_failed_download(self):
        for answer in ((22, "", "404"), (0, "<html>", ""), (0, "{}", "")):
            with mock.patch.object(rs.bm, "_run", return_value=answer):
                self.assertIsNone(rs.cask_catalog())


class ScriptSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bushel-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home, self.bin = f"{self.tmp}/home", f"{self.tmp}/bin"
        self.log = f"{self.tmp}/log"
        self.state = f"{self.tmp}/state"
        os.makedirs(self.home)
        self.write(self.log, "")
        env = mock.patch.dict(os.environ, {"HOME": self.home, "BUSHEL_STATE_DIR": self.state,
                                           "BUSHEL_CONFIG_DIR": f"{self.tmp}/cfg",
                                           "BUSHEL_SETTINGS_FILE": f"{self.tmp}/cfg/settings.yml"})
        env.start()
        self.addCleanup(env.stop)
        self.fake("brew", 'case "$*" in *bad*) exit 1 ;; esac')
        self.fake("launchctl", 'case "$1 $2" in "print "*loaded) exit 0 ;; print*) exit 1 ;; esac')
        self.fake("crontab", f'if [ "$1" = -l ]; then cat "{self.tmp}/crontab" 2>/dev/null; '
                             f'else cp "$1" "{self.tmp}/crontab"; fi')

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def fake(self, tool, body=""):
        self.write(f"{self.bin}/{tool}", f'#!/bin/bash\necho "{tool}|$(IFS="|"; echo "$*")" >>"{self.log}"\n{body}\n')
        os.chmod(f"{self.bin}/{tool}", 0o755)

    def run_script(self, text, answers=""):
        for real in ("/opt/homebrew", "/usr/local"):  # this Mac's own brew and nvm stay out of the tests
            text = text.replace(real, f"{self.tmp}/no-homebrew")
        self.assertNotRegex(text, r"/opt/homebrew|/usr/local")
        path = f"{self.tmp}/script.sh"
        rs.save(path, text)
        env = {"HOME": self.home, "PATH": f"{self.bin}:/usr/bin:/bin", "LC_ALL": "en_US.UTF-8"}
        for tool in ("brew", "launchctl", "crontab"):  # never the real ones
            found = subprocess.run(["/bin/bash", "-c", f"command -v {tool}"], env=env, capture_output=True, text=True)
            self.assertEqual(found.stdout.strip(), f"{self.bin}/{tool}")
        r = subprocess.run(["/bin/bash", path], env=env, input=answers, capture_output=True, text=True, timeout=30)
        return r, self.read(self.log).splitlines()


class TestSoftwareScript(ScriptSandbox):
    def test_installs_continues_and_reports(self):
        self.write(f"{self.home}/.nvm/nvm.sh", f'nvm() {{ echo "nvm|$*" >>"{self.log}"; }}\n')
        self.write(f"{self.home}/.sdkman/bin/sdkman-init.sh", f'sdk() {{ echo "sdk|$*" >>"{self.log}"; }}\n')
        os.makedirs(f"{self.home}/Applications/ZZ Here.app")
        apps = [{"cask": "bad", "name": "ZZ Bad"}, {"cask": "here", "name": "ZZ Here"},
                {"cask": "good", "name": "ZZ Good"}]
        r, log = self.run_script(rs.software_script(apps, ["v20.1.0"], ["java 21-tem"]))
        self.assertEqual(log, ["brew|install|--cask|bad", "brew|install|--cask|good",
                               "nvm|install v20.1.0", "sdk|install java 21-tem"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("ZZ Bad (brew install --cask bad)", r.stdout.split("did not work")[1])
        self.assertIn("ZZ Here is already installed", r.stdout)

    def test_missing_version_managers_are_reported(self):
        r, _ = self.run_script(rs.software_script([], ["v20.1.0"], ["java 21-tem"]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Node v20.1.0", r.stdout.split("did not work")[1])
        self.assertIn("java 21-tem", r.stdout.split("did not work")[1])

    def test_names_from_the_backup_are_never_run(self):
        evil = f"ZZ $(touch {self.tmp}/pwned)`touch {self.tmp}/pwned`'; touch {self.tmp}/pwned\ntouch {self.tmp}/pwned"
        r, log = self.run_script(rs.software_script([{"cask": "good", "name": evil}], [], []))
        self.assertEqual((r.returncode, log), (0, ["brew|install|--cask|good"]))
        self.assertFalse(os.path.exists(f"{self.tmp}/pwned"))

    def test_nothing_to_do_makes_no_script(self):
        self.assertIsNone(rs.software_script([], [], []))
        self.assertIsNone(rs.jobs_script([], None))


class TestSettingsScript(ScriptSandbox):
    def test_sets_power_browser_and_font(self):
        self.fake("sudo", 'case "$*" in *womp*) exit 1 ;; esac')
        self.fake("osascript", 'cat >/dev/null; case "$*" in *JavaScript*com.zz*) echo ok ;; '
                               '*JavaScript*) echo missing ;; *) echo MesloLGS-NF-Regular ;; esac')
        self.write(f"{self.home}/Library/Fonts/MesloLGS NF Regular.ttf", "x")
        r, log = self.run_script(rs.settings_script([("-b", "displaysleep", "5"), ("-c", "womp", "1")],
                                                    {"https": "com.zz.browser", "mailto": "com.none"}, "F"))
        self.assertEqual(log, ["sudo|pmset|-b|displaysleep|5", "sudo|pmset|-c|womp|1",
                               "osascript|-l|JavaScript|-|https|com.zz.browser",
                               "osascript|-l|JavaScript|-|mailto|com.none", "osascript|-|F"])
        failures = r.stdout.split("did not work")[1]
        self.assertIn("womp", failures)
        self.assertIn("com.none is not installed yet", failures)
        self.assertNotIn("Terminal font", failures)
        self.assertIsNone(rs.settings_script([], {}))


class TestJobsScript(ScriptSandbox):
    def setUp(self):
        super().setUp()
        self.plist = f"{self.home}/Library/LaunchAgents/x.plist"
        self.write(self.plist, "x")
        self.cron = f"{self.state}/restored-crontab.txt"
        self.write(self.cron, "0 1 * * * new\n")

    def test_asks_before_each_job(self):
        agents = [(self.plist, "a.yes", "/no/such/tool", "/no/such/tool --go"), (self.plist, "a.no", "", "y"),
                  (self.plist, "a.loaded", "", "z")]
        r, log = self.run_script(rs.jobs_script(agents, self.cron), "y\nn\ny\n")
        uid = os.getuid()
        self.assertEqual([x for x in log if "bootstrap" in x], [f"launchctl|bootstrap|gui/{uid}|{self.plist}"])
        self.assertIn("/no/such/tool is not on this Mac yet", r.stdout)
        self.assertIn("a.loaded is already loaded", r.stdout)
        self.assertEqual(self.read(f"{self.tmp}/crontab"), "0 1 * * * new\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_answer_changes_nothing(self):
        _, log = self.run_script(rs.jobs_script([(self.plist, "a.b", "", "x")], self.cron), "")
        self.assertFalse([x for x in log if "bootstrap" in x])
        self.assertFalse(os.path.exists(f"{self.tmp}/crontab"))

    def test_existing_crontab_is_kept_as_a_copy(self):
        self.write(f"{self.tmp}/crontab", "5 5 * * * mine\n")
        self.run_script(rs.jobs_script([], self.cron), "y\n")
        kept = [f for f in os.listdir(self.state) if ".replaced-" in f]
        self.assertEqual(self.read(f"{self.state}/{kept[0]}"), "5 5 * * * mine\n")
        r, _ = self.run_script(rs.jobs_script([], self.cron), "")
        self.assertIn("already in place", r.stdout)


class TestRestoreInventory(ScriptSandbox):
    def setUp(self):
        super().setUp()
        self.inv = f"{self.tmp}/inv"
        apps = [{"name": "ZZ Editor", "bundle_id": "com.zz.editor", "version": "1"},
                {"name": "ZZ Nowhere", "bundle_id": "", "version": "2.5"}]
        self.write(f"{self.inv}/applications.json", json.dumps({"manual": apps}))
        self.write(f"{self.inv}/nvm-node.txt", "v20.1.0\n")
        self.write(f"{self.inv}/crontab.txt", "0 1 * * * x\n")
        os.makedirs(f"{self.inv}/LaunchAgents")
        with open(f"{self.inv}/LaunchAgents/a.plist", "wb") as f:
            plistlib.dump({"Label": "a.label", "ProgramArguments": ["/usr/bin/true", "a b"]}, f)

    def restore(self, dry_run, catalog=CATALOG):
        checklist = []
        with mock.patch.object(rs, "cask_catalog", return_value=catalog):
            st = rm.restore_inventory(self.inv, dry_run, False, lambda m: None, checklist)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rm.print_human({"dry_run": dry_run, "source": "s", "steps": {"inventory": st}, "checklist": checklist})
        return st, checklist, out.getvalue()

    def test_dry_run_lists_everything_and_writes_nothing(self):
        st, checklist, out = self.restore(True)
        self.assertFalse(os.path.exists(self.state))
        self.assertFalse(os.path.exists(f"{self.home}/Library"))
        self.assertIn("ZZ Editor → zz-editor", out)
        self.assertIn("ZZ Nowhere 2.5", out.split("Reinstall by hand")[1])
        self.assertIn("the restore creates it", checklist[0])
        self.assertEqual(st["background_jobs"], ["a.label", "crontab"])

    def test_restore_writes_two_separate_scripts(self):
        st, _, _ = self.restore(False)
        software, jobs = (self.read(st["scripts"][k]) for k in ("software", "background_jobs"))
        self.assertIn("\napp zz-editor 'ZZ Editor'\nnode v20.1.0\n", software)
        self.assertNotIn("launchctl", software)
        self.assertNotIn("crontab", software)
        self.assertIn(f"agent {self.home}/Library/LaunchAgents/a.plist a.label /usr/bin/true", jobs)
        self.assertNotIn("brew", jobs)
        self.assertTrue(os.access(st["scripts"]["software"], os.X_OK))
        again, _, _ = self.restore(False)  # restored agents stay in the script until they are loaded
        self.assertEqual(again["background_jobs"], ["a.label", "crontab"])

    def test_offline(self):
        st, _, out = self.restore(False, None)
        self.assertEqual([a["name"] for a in st["reinstall_by_hand"]], ["ZZ Editor", "ZZ Nowhere"])
        self.assertIn("could not be downloaded", out)
        self.assertNotIn("no clear match", out)

    def test_casks_that_need_a_password_go_to_the_script(self):
        self.write(f"{self.inv}/Brewfile", 'tap "a/b"\ncask "a/b/zz-vpn"\ncask "zz-plain"\ncask \'zz-have\'\n')
        info = {"casks": [{"token": "zz-vpn", "artifacts": [{"pkg": ["x.pkg"]}]},
                          {"token": "zz-plain", "artifacts": [{"app": ["P.app"]}]}]}
        installed = ["zz-have"]

        def run(cmd, **kw):
            if cmd[:3] == ["brew", "bundle", "check"]:
                return 1, "", ""
            if cmd[:2] == ["brew", "list"]:
                return 0, "\n".join(installed), ""
            if cmd[:2] == ["brew", "info"]:
                self.assertEqual(cmd[4:], ["a/b/zz-vpn", "zz-plain"])
                return 0, json.dumps(info), ""
            return 1, "", ""

        def stream(cmd, timeout=None, env=None):
            self.assertEqual(env["HOMEBREW_BUNDLE_CASK_SKIP"], "a/b/zz-vpn")
            installed.append("zz-plain")
            return 0

        with mock.patch.object(rm.bm, "_run", run), mock.patch.object(rm, "_stream", stream), \
                mock.patch.object(rm.shutil, "which", lambda t: t if t == "brew" else None), \
                mock.patch.object(rs, "cask_catalog", return_value=None):
            dry = rm.restore_inventory(self.inv, True, True, lambda m: None, [])
            st = rm.restore_inventory(self.inv, False, True, lambda m: None, [])
        self.assertEqual((dry["password_casks"], st["password_casks"]), (["a/b/zz-vpn"], ["a/b/zz-vpn"]))
        self.assertEqual(st["errors"], 0)
        self.assertIn("\ncask a/b/zz-vpn\n", self.read(st["scripts"]["software"]))

    def test_older_backup_still_gets_the_prompt_font(self):
        self.assertNotIn("macos_settings", self.restore(False)[0]["scripts"])
        self.write(f"{self.tmp}/dotfiles/.p10k.zsh", "x")
        st, _, out = self.restore(False)
        self.assertIn("\nterminal_font MesloLGS-NF-Regular\n", self.read(st["scripts"]["macos_settings"]))
        self.assertIn("no macOS settings", out)

    def test_scripts_are_only_run_after_a_yes(self):
        st, _, _ = self.restore(False)
        r = {"dry_run": False, "steps": {"inventory": st}}
        with mock.patch.object(rm.subprocess, "run") as run:
            rm.offer_scripts(r, lambda q: False)
            rm.offer_scripts(dict(r, dry_run=True), lambda q: True)
            run.assert_not_called()
            rm.offer_scripts(r, lambda q: "software" in q)
            run.assert_called_once_with(["/bin/bash", st["scripts"]["software"]])

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_scripts_pass_shellcheck(self):
        st, _, _ = self.restore(False)
        rs.save(f"{self.tmp}/settings.sh", rs.settings_script([("-b", "displaysleep", "5")], {"https": "a.b"}, "F"))
        st["scripts"]["macos_settings"] = f"{self.tmp}/settings.sh"
        r = subprocess.run(["shellcheck", "-e", "SC1090,SC1091", *st["scripts"].values()], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
