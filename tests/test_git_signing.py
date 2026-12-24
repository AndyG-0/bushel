#!/usr/bin/env python3
"""Tests for cli/git_signing.py and where restore and doctor use it.

git, gpg and gh are faked: nothing reads this Mac's keys or settings or asks GitHub.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_backup import Sandbox, write  # noqa: E402

import doctor  # noqa: E402
import git_signing as gs  # noqa: E402
import restore_manager as rm  # noqa: E402

KEY = "AAAABBBBCCCCDDDD"
FPR = "0123456789ABCDEF0123" + "4567" + "AAAABBBBCCCCDDDD"
SUB = "EEEEFFFF00001111"
GRIP, SUBGRIP = "A" * 40, "B" * 40
EMAIL = "you@example.com"
NOREPLY = "12345+you@users.noreply.github.com"


def colons(email=EMAIL, caps="scESC", validity="u", secret="+", key=KEY, fpr=FPR):
    return "\n".join([
        f"sec:{validity}:3072:1:{key}:1753591665:::u:::{caps}:::{secret}:::23::0:",
        f"fpr:::::::::{fpr}:",
        f"grp:::::::::{GRIP}:",
        f"uid:u::::1753591665::HASH::Your Name <{email}>::::::::::0:",
        f"ssb:u:3072:1:{SUB}:1753591665::::::e:::+:::23:",
        f"fpr:::::::::{'9' * 24}{SUB}:",
        f"grp:::::::::{SUBGRIP}:",
    ]) + "\n"


def agent(protection="P"):
    return "".join(f"S KEYINFO {g} D - - - {protection} - - -\n" for g in (GRIP, SUBGRIP)) + "OK\n"


class Fake:
    """Answers git, gpg and gh the way a configured (or not) Mac would."""

    def __init__(self, **git):
        self.git = {"user.email": EMAIL, "user.name": "Your Name", **git}
        self.keys = colons()
        self.agent = agent()
        self.login = "you"
        self.github = []
        self.calls = []

    def __call__(self, cmd, timeout=15):
        self.calls.append(cmd)
        if cmd[0] == "git":
            v = self.git.get(cmd[-1])
            return None if v is None else v + "\n"
        if cmd[0] == "gpg":
            return self.keys
        if cmd[0] == "gpg-connect-agent":
            return self.agent
        if cmd[:3] == ["gh", "api", "user"]:
            return None if self.login is None else self.login + "\n"
        if cmd[:2] == ["gh", "api"]:
            return None if self.github is None else json.dumps(self.github)
        raise AssertionError(f"unexpected command {cmd}")


def gh_key(key_id=KEY, emails=((EMAIL, True),), subkeys=(SUB,), revoked=False):
    return {"key_id": key_id, "revoked": revoked, "emails": [{"email": e, "verified": v} for e, v in emails],
            "subkeys": [{"key_id": s} for s in subkeys]}


CONFIGURED = {"user.signingkey": KEY, "commit.gpgsign": "true", "tag.gpgsign": "true"}


class Base(unittest.TestCase):
    def setUp(self):
        self.gnupg = tempfile.mkdtemp(prefix="bushel-gnupg-")
        self.addCleanup(shutil.rmtree, self.gnupg, True)
        env = mock.patch.dict(os.environ, {"GNUPGHOME": self.gnupg})
        env.start()
        self.addCleanup(env.stop)

    def ids(self, res):
        return [p["id"] for p in res["problems"]]

    def cmds(self, res):
        return [c for p in res["problems"] for c in p["commands"]]


class TestKeys(Base):
    def test_parses_signing_keys_with_subkeys_and_emails(self):
        keys = gs.secret_keys(Fake())
        self.assertEqual(len(keys), 1)
        self.assertEqual(keys[0]["id"], KEY)
        self.assertEqual(keys[0]["fpr"], FPR)
        self.assertEqual([p["id"] for p in keys[0]["parts"]], [KEY, SUB])
        self.assertEqual([p["grip"] for p in keys[0]["parts"]], [GRIP, SUBGRIP])
        self.assertEqual(gs.emails(keys[0]), [EMAIL])

    def test_unusable_keys_are_left_out(self):
        for kw in ({"caps": "eE"}, {"validity": "r"}, {"validity": "e"}, {"secret": "#"}):
            f = Fake()
            f.keys = colons(**kw)
            self.assertEqual(gs.secret_keys(f), [], kw)

    def test_no_gnupg_folder_means_no_gpg_call(self):
        f = Fake()
        with mock.patch.dict(os.environ, {"GNUPGHOME": os.path.join(self.gnupg, "absent")}):
            self.assertEqual(gs.secret_keys(f), [])
        self.assertEqual(f.calls, [])

    def test_signing_key_matches_short_long_fingerprint_and_bang(self):
        key = gs.secret_keys(Fake())[0]
        for ref in (KEY, KEY[-8:], FPR, f"0x{KEY}", f"{SUB}!", KEY.lower()):
            self.assertTrue(gs._matches(key, ref), ref)
        self.assertFalse(gs._matches(key, "1234567812345678"))
        self.assertFalse(gs._matches(key, ""))


class TestCheck(Base):
    def test_nothing_to_say_without_a_key(self):
        f = Fake()
        f.keys = ""
        self.assertEqual(gs.check(run=f), {"applies": False, "key": None, "github": None, "problems": []})

    def test_ssh_signing_or_signing_turned_off_is_left_alone(self):
        for git in ({"gpg.format": "ssh"}, {"gpg.format": "x509"}, {"commit.gpgsign": "false"}):
            self.assertFalse(gs.check(run=Fake(**git))["applies"], git)

    def test_a_restored_key_that_nothing_uses(self):
        """The case that started this: key copied, git and GitHub never told."""
        f = Fake(**{"user.email": NOREPLY})
        res = gs.check(run=f)
        self.assertTrue(res["applies"])
        self.assertEqual(res["key"], KEY)
        self.assertEqual(res["github"], "missing")
        self.assertEqual(self.ids(res), ["signingkey", "gpgsign", "email", "pinentry", "github"])
        cmds = self.cmds(res)
        self.assertIn(f"git config --global user.signingkey {KEY}", cmds)
        self.assertIn("git config --global commit.gpgsign true", cmds)
        self.assertIn("git config --global tag.gpgsign true", cmds)
        self.assertIn(f"gpg --quick-add-uid {FPR} 'Your Name <{NOREPLY}>'", cmds)
        self.assertIn("gh auth refresh -h github.com -s write:gpg_key", cmds)
        self.assertIn(f"gpg --armor --export {KEY} | gh gpg-key add -", cmds)

    def test_fully_set_up(self):
        f = Fake(**CONFIGURED)
        f.github = [gh_key()]
        write(os.path.join(self.gnupg, "gpg-agent.conf"), "pinentry-program /opt/homebrew/bin/pinentry-mac\n")
        res = gs.check(run=f)
        self.assertEqual((res["problems"], res["github"]), ([], "has"))

    def test_offline_never_asks_github(self):
        f = Fake(**CONFIGURED)
        f.agent = agent("C")
        res = gs.check(online=False, run=f)
        self.assertEqual((res["problems"], res["github"]), ([], None))
        self.assertFalse([c for c in f.calls if c[0] == "gh"])

    def test_only_tags_unsigned(self):
        f = Fake(**{**CONFIGURED, "tag.gpgsign": None})
        f.agent = agent("C")
        res = gs.check(online=False, run=f)
        self.assertEqual(self.ids(res), ["gpgsign"])
        self.assertEqual(res["problems"][0]["what"], "Tags are not signed")

    def test_signing_key_that_is_not_here(self):
        f = Fake(**{**CONFIGURED, "user.signingkey": "1234567812345678"})
        f.agent = agent("C")
        res = gs.check(online=False, run=f)
        self.assertEqual(self.ids(res), ["signingkey"])
        self.assertIn("not one of this Mac's secret keys", res["problems"][0]["what"])

    def test_picks_the_key_with_the_commit_email(self):
        f = Fake(**{"commit.gpgsign": "true", "tag.gpgsign": "true"})
        other = "1111222233334444"
        f.keys = colons(email="other@example.com", key=other, fpr="F" * 24 + other) + colons()
        f.agent = agent("C")
        res = gs.check(online=False, run=f)
        self.assertEqual(res["key"], KEY)
        self.assertIn(other, res["problems"][0]["what"])

    def test_no_pinentry_advice_for_a_key_without_passphrase(self):
        f = Fake(**CONFIGURED)
        f.agent = agent("C")
        self.assertNotIn("pinentry", self.ids(gs.check(online=False, run=f)))
        f.agent = None  # agent unreachable: assume a passphrase
        self.assertIn("pinentry", self.ids(gs.check(online=False, run=f)))

    def test_gh_not_signed_in(self):
        f = Fake(**CONFIGURED)
        f.agent, f.login = agent("C"), None
        res = gs.check(run=f)
        self.assertEqual(res["github"], "unknown")
        self.assertIn("gh is not signed in", res["problems"][0]["what"])
        self.assertEqual(res["problems"][0]["commands"][0], "gh auth login -h github.com -s write:gpg_key")

    def test_github_lookup_failing(self):
        f = Fake(**CONFIGURED)
        f.agent, f.github = agent("C"), None
        res = gs.check(run=f)
        self.assertEqual(res["github"], "unknown")
        self.assertEqual(res["problems"][0]["commands"][0], "gh auth refresh -h github.com -s write:gpg_key")

    def test_github_has_the_key_by_its_subkey_but_without_the_email(self):
        f = Fake(**CONFIGURED)
        f.agent = agent("C")
        f.github = [gh_key(key_id="9999999999999999", subkeys=(SUB,), emails=((EMAIL, False),))]
        res = gs.check(run=f)
        self.assertEqual(res["github"], "has")
        self.assertEqual(self.ids(res), ["github"])
        self.assertEqual(res["problems"][0]["commands"],
                         ["gh auth refresh -h github.com -s admin:gpg_key", "gh gpg-key delete 9999999999999999 --yes",
                          f"gpg --armor --export {KEY} | gh gpg-key add -"])

    def test_a_revoked_copy_on_github_does_not_count(self):
        f = Fake(**CONFIGURED)
        f.agent = agent("C")
        f.github = [gh_key(revoked=True)]
        self.assertEqual(gs.check(run=f)["github"], "missing")

    def test_email_case_is_kept_in_commands_but_ignored_when_comparing(self):
        f = Fake(**{**CONFIGURED, "user.email": "You@example.com"})
        f.agent = agent("C")
        self.assertEqual(gs.check(online=False, run=f)["problems"], [])
        f.git["user.email"] = "Me@example.com"
        self.assertIn(f"gpg --quick-add-uid {FPR} 'Your Name <Me@example.com>'", self.cmds(gs.check(online=False, run=f)))

    def test_checklist_lines(self):
        res = {"key": KEY, "problems": [{"id": "x", "what": "Commits are not signed",
                                         "commands": ["git config --global commit.gpgsign true", "b"]}]}
        self.assertEqual(gs.checklist(res),
                         [f"Git signing ({KEY}): Commits are not signed. Run: git config --global commit.gpgsign true; b"])


class TestDoctorAndRestore(Sandbox):
    PROBLEM = {"applies": True, "key": KEY, "github": "missing",
               "problems": [{"id": "github", "what": "GitHub (you) doesn't have this key", "commands": ["c1", "c2"]}]}

    def test_doctor_warns_with_the_commands(self):
        r = doctor.Report(lambda m: None)
        with mock.patch.object(gs, "check", return_value=self.PROBLEM) as check:
            doctor.check_signing(r, False)
        check.assert_called_once_with(online=False)
        (c,) = r.checks
        self.assertEqual((c["id"], c["status"]), ("signing", doctor.WARN))
        self.assertEqual(c["items"], ["GitHub (you) doesn't have this key: c1; c2"])
        self.assertIn("commit.gpgsign false", c["fix"])

    def test_doctor_ok_and_silent(self):
        r = doctor.Report(lambda m: None)
        with mock.patch.object(gs, "check", return_value={**self.PROBLEM, "problems": [], "github": "has"}):
            doctor.check_signing(r, True)
        self.assertEqual(r.checks[0]["status"], doctor.OK)
        self.assertIn("GitHub has the key", r.checks[0]["detail"])
        r = doctor.Report(lambda m: None)
        with mock.patch.object(gs, "check", return_value={"applies": False, "key": None, "github": None, "problems": []}):
            doctor.check_signing(r, True)
        self.assertEqual(r.checks, [])

    def restore(self, **kw):
        write(f"{self.home}/.gitconfig", "[user]\n")
        cfg = self.config()
        import backup_manager as bm
        self.assertTrue(bm.run_backup(cfg, categories=["dotfiles"])["success"])
        return rm.restore(cfg, rm.resolve_source(cfg, self.dest), categories=["dotfiles"], install_software=False, **kw)

    def test_restore_lists_the_steps(self):
        with mock.patch.object(gs, "check", return_value=self.PROBLEM):
            r = self.restore()
        self.assertIn(f"Git signing ({KEY}): GitHub (you) doesn't have this key. Run: c1; c2", r["checklist"])
        self.assertLess(r["checklist"].index(gs.checklist(self.PROBLEM)[0]),
                        r["checklist"].index("GitHub CLI: gh auth status (gh auth login if needed)"))

    def test_dry_run_does_not_check(self):
        with mock.patch.object(gs, "check", return_value=self.PROBLEM) as check:
            self.restore(dry_run=True)
        check.assert_not_called()

    def test_a_failing_check_does_not_fail_the_restore(self):
        with mock.patch.object(gs, "check", side_effect=RuntimeError("boom")):
            r = self.restore()
        self.assertTrue(r["success"], r)
        self.assertTrue(any("could not be checked (boom)" in c for c in r["checklist"]))


if __name__ == "__main__":
    unittest.main()
