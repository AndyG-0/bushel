#!/usr/bin/env python3
"""
Integration tests for gui/server.py (REST API & Static Assets for CLI/GUI Parity)
"""

import os
import sys
import json
import threading
import urllib.request
import unittest
import urllib.error
from unittest.mock import patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_DIR = os.path.join(REPO_ROOT, "cli")
for p in (CLI_DIR, REPO_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from gui.server import create_server


class TestGUIServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server(host="127.0.0.1", port=0)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _get_json(self, path):
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path, payload):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_static_frontend_served(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("macOS Blueprint Setup", html)

        with urllib.request.urlopen(f"{self.base_url}/styles.css", timeout=5) as resp:
            self.assertEqual(resp.status, 200)

        with urllib.request.urlopen(f"{self.base_url}/app.js", timeout=5) as resp:
            self.assertEqual(resp.status, 200)

    def test_api_status_parity(self):
        data = self._get_json("/api/status")
        self.assertIn("last_run", data)
        self.assertIn("channel", data)
        self.assertIn("brew_autoupdate", data)
        self.assertIn("schedule", data)
        self.assertIn("catalog_summary", data)
        self.assertIn("disk", data)

    def test_api_catalog_and_storage(self):
        cat = self._get_json("/api/catalog")
        self.assertIn("core", cat)
        self.assertIn("optional", cat)
        self.assertIn("vscode_extensions", cat)

        st = self._get_json("/api/storage")
        self.assertIn("disk", st)
        self.assertIn("categories", st)

    def test_api_channel_and_logs(self):
        ch = self._get_json("/api/channel")
        self.assertIn("active_channel", ch)
        self.assertIn("available_channels", ch)

        sync_res = self._post_json("/api/channel", {"action": "sync", "dry_run": True})
        self.assertTrue(sync_res["ok"])

        logs = self._get_json("/api/logs")
        self.assertIn("last_run", logs)
        self.assertIn("history", logs)
        self.assertIn("log", logs)

    def _post_expect_error(self, path, payload, code=400):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers={"Content-Type": "application/json"}, method="POST"
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, code)
        return json.loads(ctx.exception.read().decode("utf-8"))

    def _run_async_and_capture(self, payload):
        """POST an async playbook run with execute_playbook mocked; return (response, call kwargs)."""
        called = threading.Event()
        captured = {}

        def fake_exec(playbook, **kwargs):
            captured["playbook"] = playbook
            captured.update(kwargs)
            called.set()
            return {"run_id": kwargs.get("run_id"), "success": True, "status": "success"}

        with patch("gui.server.execute_playbook", side_effect=fake_exec):
            res = self._post_json("/api/playbook/run", dict(payload, **{"async": True}))
            self.assertTrue(called.wait(5), "background playbook thread did not start")
        return res, captured

    def test_upgrade_targets_endpoint(self):
        data = self._get_json("/api/upgrades/targets")
        ids = [t["id"] for t in data["targets"]]
        self.assertIn("brew", ids)
        self.assertIn("system", ids)
        self.assertIn("devtools", data["aliases"])

    def test_async_upgrade_run_returns_run_id_and_resolves_targets(self):
        res, call = self._run_async_and_capture({"playbook": "update.yml", "targets": ["brew", "system"], "dry_run": True})
        self.assertTrue(res["ok"])
        self.assertTrue(res["run_id"])
        self.assertEqual(call["run_id"], res["run_id"])
        self.assertEqual(call["playbook"], "update.yml")
        self.assertEqual(call["tags"], ["brew", "casks", "system"])
        self.assertEqual(call["extra_vars"], {"update_system_software": "true"})
        self.assertTrue(call["dry_run"])

    def test_async_blueprint_items_resolve_tags(self):
        res, call = self._run_async_and_capture({"playbook": "setup.yml", "blueprint_items": ["vscode"], "dry_run": True})
        self.assertTrue(res["run_id"])
        self.assertIn("vscode", call["tags"])

    def test_bad_inputs_return_400(self):
        err = self._post_expect_error("/api/playbook/run", {"playbook": "update.yml", "targets": ["bogus"]})
        self.assertIn("bogus", err["error"])
        self._post_expect_error("/api/playbook/run", {"playbook": "evil.yml"})
        self._post_expect_error("/api/playbook/run", {"playbook": "cleanup.yml", "tags": ["bogus"]})
        self._post_expect_error("/api/playbook/run", {"playbook": "setup.yml", "targets": ["brew"]})

    def test_logs_offset_tailing(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            log = os.path.join(td, "run.log")
            with open(log, "w") as f:
                f.write("hello\n")
            record = {"run_id": "live-1", "status": "running", "success": None, "log_file": log}
            with patch("cli.state_manager.get_run_record", return_value=record):
                c1 = self._get_json("/api/logs?run_id=live-1&offset=0")
                self.assertEqual(c1["content"], "hello\n")
                self.assertFalse(c1["done"])
                with open(log, "a") as f:
                    f.write("world\n")
                c2 = self._get_json(f"/api/logs?run_id=live-1&offset={c1['offset']}")
        self.assertEqual(c2["content"], "world\n")

    def test_runs_active_and_daemon_log(self):
        self.assertIn("runs", self._get_json("/api/runs/active"))
        dl = self._get_json("/api/schedule/daemon-log?lines=5")
        self.assertIn("exists", dl)
        self.assertIn("log_file", dl)

    def test_outdated_endpoint(self):
        fake = [{"id": "brew", "name": "Homebrew", "kind": "outdated", "available": False,
                 "up_to_date": False, "items": [], "raw": "", "error": None}]
        with patch("gui.server.actions.scan_outdated", return_value=fake):
            data = self._get_json("/api/outdated")
        self.assertEqual(data["results"][0]["id"], "brew")

    def test_optional_bulk_validates_and_persists(self):
        self._post_expect_error("/api/optional/bulk", {"ids": ["not-a-package"], "enabled": True})
        with patch("gui.server.actions.set_optional_bulk", return_value=["iterm2"]) as bulk:
            res = self._post_json("/api/optional/bulk", {"ids": ["iterm2"], "enabled": True})
        self.assertTrue(res["ok"])
        bulk.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class TestGUIBackupAPI(unittest.TestCase):
    """Backup & Restore endpoints, sandboxed in a temp HOME/config/state."""

    def setUp(self):
        import shutil
        import tempfile

        self._rm = shutil.rmtree
        self.tmp = tempfile.mkdtemp(prefix="bushel-gui-test-")
        self.home = os.path.join(self.tmp, "home")
        self.dest = os.path.join(self.tmp, "dest")
        os.makedirs(self.home)
        with open(os.path.join(self.home, ".zshrc"), "w") as f:
            f.write("export A=1\n")
        self.env = patch.dict(os.environ, {"HOME": self.home, "BUSHEL_CONFIG_DIR": os.path.join(self.tmp, "cfg"),
                                           "BUSHEL_STATE_DIR": os.path.join(self.tmp, "state")})
        self.env.start()
        self.server = create_server(host="127.0.0.1", port=0)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.env.stop()
        self._rm(self.tmp, ignore_errors=True)

    def _call(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers={"Content-Type": "application/json"},
                                     method="GET" if payload is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode("utf-8"))

    def _wait(self, job_id):
        from gui import backup_api

        job = backup_api.wait_for_job(job_id, timeout=60)
        code, chunk = self._call(f"/api/backup/job?id={job_id}&offset=0")
        self.assertEqual(code, 200)
        self.assertTrue(chunk["done"])
        return job, chunk

    def _configure(self):
        code, res = self._call("/api/backup/dest", {"action": "add", "name": "local", "type": "folder",
                                                     "target": self.dest})
        self.assertEqual(code, 200, res)
        cats = {c["id"]: c["id"] == "dotfiles" for c in res["backup"]["categories"]}
        code, res = self._call("/api/backup/categories", {"categories": cats})
        self.assertEqual(code, 200, res)

    def test_other_websites_are_refused(self):
        for headers in ({"Origin": "http://evil.example"}, {"Host": "evil.example"}):
            for data in (None, b'{"action": "remove", "name": "local"}'):
                req = urllib.request.Request(f"{self.base_url}/api/backup/dest", data=data, headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(req, timeout=5)
                with cm.exception as e:
                    self.assertEqual(e.code, 403)
        req = urllib.request.Request(f"{self.base_url}/api/backup", headers={"Origin": self.base_url})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)

    def test_browse_and_restore_single_files(self):
        self._configure()
        d = os.path.join(self.home, ".config", "git")
        os.makedirs(d)
        with open(os.path.join(d, "ignore"), "w") as f:
            f.write("x\n")
        os.chmod(os.path.join(d, "ignore"), 0o640)
        job, _ = self._wait(self._call("/api/backup/run", {})[1]["job_id"])
        self.assertTrue(job["success"], job)
        self.assertIn("dotfiles", self._call("/api/backup")[1]["coverage"])
        code, res = self._call("/api/restore/browse?source=local")
        self.assertEqual([e["category"] for e in res["entries"]], ["dotfiles"])
        code, res = self._call("/api/restore/browse?source=local&category=dotfiles")
        self.assertIn(".zshrc", [e["name"] for e in res["entries"]])
        self.assertNotIn(".bushel-meta.json", [e["name"] for e in res["entries"]])
        for bad in ("../..", "/etc", ".config/../../.."):
            code, res = self._call(f"/api/restore/browse?source=local&category=dotfiles&path={bad}")
            self.assertEqual(code, 400, bad)
        self.assertEqual(self._call("/api/restore/browse?source=local&category=secrets")[0], 400)
        # dry run first, then in place with a safety copy
        with open(os.path.join(self.home, ".zshrc"), "w") as f:
            f.write("edited after the backup\n")
        body = {"source": "local", "category": "dotfiles", "paths": [".zshrc"]}
        job, _ = self._wait(self._call("/api/restore/paths", body)[1]["job_id"])
        self.assertEqual(job["result"]["stats"]["replaced"], 1)
        with open(os.path.join(self.home, ".zshrc")) as f:
            self.assertEqual(f.read(), "edited after the backup\n")
        job, _ = self._wait(self._call("/api/restore/paths", dict(body, dry_run=False))[1]["job_id"])
        self.assertTrue(job["success"])
        with open(os.path.join(self.home, ".zshrc")) as f:
            self.assertEqual(f.read(), "export A=1\n")
        self.assertTrue(os.path.exists(os.path.join(self.home, ".zshrc.bushel-pre-restore")))
        # a folder, copied elsewhere, with its permissions
        out = os.path.join(self.tmp, "out")
        job, _ = self._wait(self._call("/api/restore/paths", dict(body, paths=[".config"], to=out, dry_run=False))[1]["job_id"])
        self.assertTrue(job["success"], job)
        self.assertEqual(os.stat(os.path.join(out, ".config", "git", "ignore")).st_mode & 0o777, 0o640)
        # nothing outside the backup can be read or written
        for bad in ("../../manifest.json", "nope"):
            job, _ = self._wait(self._call("/api/restore/paths", dict(body, paths=[bad], to=out, dry_run=False))[1]["job_id"])
            self.assertFalse(job["success"], bad)

    def test_home_and_doctor_endpoints(self):
        from gui import backup_api

        self._configure()
        self.assertIsNone(self._call("/api/backup")[1]["doctor"])
        big = os.path.join(self.home, "project")
        os.makedirs(big)
        with open(os.path.join(big, "a"), "w") as f:
            f.write("a")
        job, _ = self._wait(self._call("/api/backup/home", {"action": "scan"})[1]["job_id"])
        self.assertIn("project", [i["path"] for i in job["result"]["items"]])
        self.assertNotIn("summary unavailable", "".join(job["lines"]))
        code, res = self._call("/api/backup/home", {"action": "exclude", "items": ["project"]})
        self.assertEqual(res["backup"]["home"]["exclude"], ["project"])
        self.assertEqual(self._call("/api/backup/home", {"action": "bogus"})[0], 400)
        self.assertEqual(self._call("/api/backup/home", {"action": "include"})[0], 400)
        code, res = self._call("/api/backup/home", {"action": "enable"})
        self.assertTrue(res["backup"]["home"]["enabled"])
        fake = {"status": "warn", "exit_code": 1, "counts": {}, "checks": [], "checked_at": "x", "summary": "s"}
        with patch.object(backup_api.doctor, "run", return_value=fake):
            job, _ = self._wait(self._call("/api/backup/doctor", {})[1]["job_id"])
        self.assertTrue(job["success"])  # the check ran; its findings are the result

    def test_setup_wizard_endpoints(self):
        from gui import backup_api

        code, data = self._call("/api/backup/setup")
        self.assertEqual(code, 200)
        self.assertFalse(data["checklist"]["complete"])
        self.assertEqual(data["checklist"]["next_step"], "Choose where backups go")
        # probe tests without saving
        code, res = self._call("/api/backup/dest", {"action": "probe", "type": "folder", "name": "local",
                                                     "target": self.dest})
        self.assertEqual(code, 200, res)
        self.assertTrue(res["test"]["ok"])
        self.assertEqual(self._call("/api/backup")[1]["config"]["destinations"], [])
        code, res = self._call("/api/backup/dest", {"action": "probe", "type": "smb", "target": "ftp://x"})
        self.assertEqual(code, 400)
        # invalid plan → 400 and nothing saved
        plan = {"destinations": [{"type": "folder", "name": "local", "target": self.dest}],
                "schedule": {"frequency": "daily", "time": "99:99"}}
        code, res = self._call("/api/backup/setup", plan)
        self.assertEqual(code, 400)
        self.assertIn("Invalid time", res["error"])
        self.assertEqual(self._call("/api/backup")[1]["config"]["destinations"], [])
        code, res = self._call("/api/backup/setup", dict(plan, run="bogus"))
        self.assertEqual(code, 400)
        # valid plan + first backup job
        plan["schedule"]["time"] = "21:30"
        plan["categories"] = {c: c == "dotfiles" for c in ("inventory", "dotfiles", "app_configs", "secrets",
                                                          "user_data", "workspaces", "shell_history")}
        plan["run"] = "full"
        code, res = self._call("/api/backup/setup", plan)
        self.assertEqual(code, 200, res)
        self.assertTrue(any("Sandboxed" in w for w in res["applied"]["warnings"]))
        job, _ = self._wait(res["job_id"])
        self.assertTrue(job["success"], job)
        with patch.object(backup_api.bs, "is_loaded", return_value=True):
            code, data = self._call("/api/backup/setup")
        self.assertTrue(data["checklist"]["complete"], data["checklist"])

    def test_overview_and_static_tab(self):
        code, data = self._call("/api/backup")
        self.assertEqual(code, 200)
        for key in ("status", "config", "categories", "excludes", "frequencies"):
            self.assertIn(key, data)
        self.assertIn("node_modules/", data["excludes"])
        self.assertIn(".env", data["gitignore_help"])
        self.assertIn("setup", data)
        with urllib.request.urlopen(f"{self.base_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn('id="tab-backup"', html)
        self.assertIn('id="bk-wizard"', html)
        self.assertIn('id="kpi-backup-value"', html)
        code, status = self._call("/api/status")
        self.assertIn("backup", status)

    def test_config_endpoints_validate_like_cli(self):
        self._configure()
        code, res = self._call("/api/backup/schedule", {"frequency": "weekly", "time": "3:15am", "weekday": "fri",
                                                         "catch_up": False, "install": False})
        self.assertEqual(code, 200, res)
        sch = res["backup"]["config"]["schedule"]
        self.assertEqual((sch["frequency"], sch["hour"], sch["minute"], sch["weekday"], sch["catch_up"]),
                         ("weekly", 3, 15, 5, False))
        code, res = self._call("/api/backup/schedule", {"time": "25:99", "install": False})
        self.assertEqual(code, 400)
        code, res = self._call("/api/backup/workspaces", {"roots": ["~/code"], "respect_gitignore": False,
                                                           "ignore_file": ".noback"})
        self.assertEqual(res["workspaces"]["roots"], ["~/code"])
        self.assertFalse(res["workspaces"]["respect_gitignore"])
        code, res = self._call("/api/backup/workspaces", {"ignore_file": "a/b"})
        self.assertEqual(code, 400)
        code, res = self._call("/api/backup/excludes", {"patterns": ["node_modules", "custom_dir", " "]})
        self.assertEqual(res["excludes"], ["node_modules", "custom_dir"])
        code, res = self._call("/api/backup/excludes", {"reset": True})
        self.assertIn(".venv/", res["excludes"])
        code, res = self._call("/api/backup/dest", {"action": "set", "name": "local", "profile": "essentials"})
        self.assertEqual(res["backup"]["status"]["destinations"][0]["profile"], "essentials")
        code, res = self._call("/api/backup/dest", {"action": "test", "name": "local"})
        self.assertTrue(res["test"]["ok"])
        code, res = self._call("/api/backup/dest", {"action": "add", "name": "x", "type": "smb", "target": "nope"})
        self.assertEqual(code, 400)
        code, res = self._call("/api/backup/categories", {"categories": {"bogus": True}})
        self.assertEqual(code, 400)
        code, res = self._call("/api/backup/nope", {})
        self.assertEqual(code, 404)

    def test_backup_verify_restore_jobs(self):
        self._configure()
        code, res = self._call("/api/backup/run", {"dry_run": False})
        self.assertEqual(code, 200, res)
        job, chunk = self._wait(res["job_id"])
        self.assertTrue(job["success"], chunk["content"])
        self.assertTrue(os.path.isfile(os.path.join(self.dest, os.listdir(self.dest)[0],
                                                    "current", "dotfiles", ".zshrc")))
        code, res = self._call("/api/backup/verify", {})
        job, chunk = self._wait(res["job_id"])
        self.assertTrue(job["success"], chunk["content"])
        self.assertIn("in sync", chunk["content"])
        code, res = self._call("/api/backup/list")
        self.assertEqual(len(res["backups"][0]["machines"]), 1)
        code, res = self._call("/api/restore", {"source": "local", "dry_run": True, "install_software": False})
        self.assertEqual(code, 200, res)
        job, chunk = self._wait(res["job_id"])
        self.assertTrue(job["success"], chunk["content"])
        code, chunk = self._call("/api/backup/job?id=doesnotexist")
        self.assertEqual(chunk["status"], "unknown")
