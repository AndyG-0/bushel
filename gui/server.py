#!/usr/bin/env python3
"""
Local Web / Desktop GUI Server for macOS Blueprint Setup, Maintenance & Disk Suite
Provides a REST API and single-page dashboard backed by the same action layer (cli/actions.py) as the CLI and TUI.
"""

import os
import sys
import json
import socket
import ipaddress
import threading
import subprocess
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(GUI_DIR, "static")
WORKSPACE_DIR = os.path.dirname(GUI_DIR)
CLI_DIR = os.path.join(WORKSPACE_DIR, "cli")

for p in (CLI_DIR, WORKSPACE_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from cli import actions
from gui import backup_api
from cli.actions import gather_full_status
from cli.disk_scanner import get_disk_summary, get_category_sizes
from cli.catalog import (
    get_full_catalog_summary,
    get_enabled_optional_ids,
    set_optional_package_enabled,
)
from cli.channel_manager import (
    VALID_CHANNELS,
    get_channel_status,
    update_channel_settings,
    sync_channel,
)
from cli.brew_manager import (
    get_brew_autoupdate_settings,
    update_brew_autoupdate_settings,
)
from cli.state_manager import (
    get_reports_dir,
    get_last_run_status,
    get_run_history,
    get_log_content,
    get_log_chunk,
    get_active_runs,
    new_run_id,
    execute_playbook,
)
from cli.schedule_manager import (
    get_current_schedule,
    update_schedule_in_vars,
    parse_time_input,
    unload_schedule,
    get_daemon_log,
)


def _int_param(query, name, default):
    try:
        return int(query.get(name, [default])[0])
    except (TypeError, ValueError):
        return int(default)


def start_playbook_async(playbook, tags=None, extra_vars=None, dry_run=False, pull_first=False):
    """Start a playbook in a background thread and return its run_id immediately (for live log tailing)."""
    run_id = new_run_id()
    channel = get_channel_status()["active_channel"]

    def _worker():
        if pull_first:
            try:
                sync_channel(rerun_playbook=False, dry_run=dry_run)
            except Exception:
                pass
        execute_playbook(
            playbook,
            tags=tags,
            extra_vars=extra_vars,
            dry_run=dry_run,
            stream_output=False,
            channel=channel,
            run_id=run_id,
        )

    threading.Thread(target=_worker, daemon=True).start()
    return run_id


class MacSetupGUIHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler serving static GUI assets and JSON API endpoints."""

    def log_message(self, fmt, *args):
        # Suppress noisy access logs during unit tests unless debug enabled
        if os.environ.get("MAC_SETUP_GUI_DEBUG"):
            super().log_message(fmt, *args)

    def _trusted(self):
        """Only pages of this server may use the API: no other website (Origin) and no rebound DNS name (Host)."""
        host = self.headers.get("Host", "")
        name = urllib.parse.urlsplit("//" + host).hostname or ""
        bound = self.server.server_address[0]
        origin = self.headers.get("Origin")
        local = {"127.0.0.1", "localhost", "::1", bound}
        if bound in ("0.0.0.0", "::"):  # --host asked for it: reachable by address, still not by a foreign name
            try:
                ipaddress.ip_address(name)
                local.add(name)
            except ValueError:
                local.add(socket.gethostname().lower())
        return name in local and origin in (None, f"http://{host}")

    def _send_json(self, data, status_code=200):
        payload = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_file(self, filepath, content_type):
        if not os.path.exists(filepath):
            self._send_json({"error": "File not found"}, status_code=404)
            return
        with open(filepath, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def do_GET(self):
        if not self._trusted():
            return self._send_json({"error": "Request refused: not from this page"}, status_code=403)
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # Static files
        if path in ("/", "/index.html"):
            return self._send_file(
                os.path.join(STATIC_DIR, "index.html"),
                "text/html; charset=utf-8",
            )
        if path == "/styles.css":
            return self._send_file(
                os.path.join(STATIC_DIR, "styles.css"),
                "text/css; charset=utf-8",
            )
        if path == "/app.js":
            return self._send_file(
                os.path.join(STATIC_DIR, "app.js"),
                "application/javascript; charset=utf-8",
            )
        if path == "/report":
            reports_dir = get_reports_dir()
            report_path = os.path.join(reports_dir, "latest.html")
            if not os.path.exists(report_path):
                actions.generate_report(open_browser=False)
            return self._send_file(report_path, "text/html; charset=utf-8")

        # REST API GET endpoints
        routed = backup_api.dispatch("GET", path, query=query)
        if routed is not None:
            return self._send_json(routed[0], status_code=routed[1])

        if path == "/api/status":
            return self._send_json(gather_full_status())

        if path == "/api/catalog":
            return self._send_json(get_full_catalog_summary())

        if path == "/api/storage":
            return self._send_json(
                {
                    "disk": get_disk_summary(),
                    "categories": get_category_sizes(),
                }
            )

        if path == "/api/channel":
            return self._send_json(get_channel_status())

        if path == "/api/brew-autoupdate":
            return self._send_json(get_brew_autoupdate_settings())

        if path == "/api/schedule":
            return self._send_json(gather_full_status()["schedule"])

        if path == "/api/logs":
            run_id = query.get("run_id", [None])[0]
            if "offset" in query:
                # Incremental tailing for the live run panel.
                return self._send_json(get_log_chunk(run_id, _int_param(query, "offset", 0)))
            tail = _int_param(query, "tail", 150)
            limit = _int_param(query, "limit", 25)
            return self._send_json(
                {
                    "last_run": get_last_run_status(),
                    "history": get_run_history(limit=limit),
                    "log": get_log_content(run_id=run_id, tail_lines=tail),
                }
            )

        if path == "/api/runs/active":
            return self._send_json({"runs": get_active_runs()})

        if path == "/api/upgrades/targets":
            return self._send_json({"targets": actions.get_upgrade_targets(), "aliases": actions.UPGRADE_ALIASES})

        if path == "/api/outdated":
            return self._send_json({"results": actions.scan_outdated()})

        if path == "/api/schedule/daemon-log":
            return self._send_json(get_daemon_log(lines=_int_param(query, "lines", 50)))

        self._send_json({"error": f"Unknown endpoint: {path}"}, status_code=404)

    def do_POST(self):
        if not self._trusted():
            return self._send_json({"error": "Request refused: not from this page"}, status_code=403)
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()

        routed = backup_api.dispatch("POST", path, body=body)
        if routed is not None:
            return self._send_json(routed[0], status_code=routed[1])

        if path == "/api/optional/toggle":
            pkg_id = body.get("id")
            enabled = bool(body.get("enabled", True))
            if not pkg_id:
                return self._send_json({"error": "Missing package 'id'"}, status_code=400)
            try:
                updated_list = set_optional_package_enabled(pkg_id, enabled=enabled)
                return self._send_json(
                    {
                        "ok": True,
                        "id": pkg_id,
                        "enabled": enabled,
                        "enabled_packages": updated_list,
                    }
                )
            except ValueError as e:
                return self._send_json({"error": str(e)}, status_code=400)

        if path == "/api/optional/bulk":
            ids = body.get("ids") or []
            if not isinstance(ids, list) or not ids:
                return self._send_json({"error": "Provide a non-empty 'ids' list"}, status_code=400)
            try:
                enabled_ids = actions.set_optional_bulk(
                    [str(i) for i in ids], bool(body.get("enabled", True)), set(get_enabled_optional_ids())
                )
            except ValueError as e:
                return self._send_json({"error": str(e)}, status_code=400)
            return self._send_json({"ok": True, "enabled_packages": enabled_ids})

        if path == "/api/optional/install":
            dry_run = bool(body.get("dry_run", False))
            if bool(body.get("async", False)):
                run_id = start_playbook_async("setup.yml", tags=["optional"], dry_run=dry_run)
                return self._send_json({"ok": True, "status": "started", "run_id": run_id, "playbook": "setup.yml"})
            rec = execute_playbook(
                "setup.yml",
                tags=["optional"],
                dry_run=dry_run,
                stream_output=False,
                channel=get_channel_status()["active_channel"],
            )
            return self._send_json({"ok": rec["success"], "run": rec})

        if path == "/api/playbook/run":
            try:
                playbook = actions.normalize_playbook(body.get("playbook", "setup.yml"))
                tags = actions.parse_tags(body.get("tags"))
                extra_vars = body.get("extra_vars") or None
                if extra_vars is not None and not isinstance(extra_vars, dict):
                    raise ValueError("'extra_vars' must be an object")
                if body.get("targets") is not None:
                    if playbook != "update.yml":
                        raise ValueError("'targets' is only valid with update.yml")
                    ids = actions.expand_upgrade_targets(body.get("targets") or ["all"])
                    tags, t_vars = actions.resolve_upgrade(ids)
                    if t_vars:
                        extra_vars = dict(extra_vars or {}, **t_vars)
                if body.get("blueprint_items") is not None:
                    if playbook != "setup.yml":
                        raise ValueError("'blueprint_items' is only valid with setup.yml")
                    tags = actions.resolve_blueprint_tags(body.get("blueprint_items") or [])
                    if not tags:
                        raise ValueError("No blueprint items selected")
                if playbook == "cleanup.yml" and tags:
                    actions.validate_cleanup_tags(tags)
            except ValueError as e:
                return self._send_json({"error": str(e)}, status_code=400)

            dry_run = bool(body.get("dry_run", False))
            pull_first = bool(body.get("pull_first", False))

            if bool(body.get("async", False)):
                run_id = start_playbook_async(
                    playbook, tags=tags, extra_vars=extra_vars, dry_run=dry_run, pull_first=pull_first
                )
                return self._send_json({"ok": True, "status": "started", "playbook": playbook, "run_id": run_id})

            if pull_first:
                sync_channel(rerun_playbook=False, dry_run=dry_run)
            rec = execute_playbook(
                playbook,
                tags=tags,
                extra_vars=extra_vars,
                dry_run=dry_run,
                stream_output=False,
                channel=get_channel_status()["active_channel"],
            )
            return self._send_json({"ok": rec["success"], "run": rec})

        if path == "/api/channel":
            action = body.get("action", "set")
            channel = body.get("channel")
            if channel and channel not in VALID_CHANNELS:
                return self._send_json({"error": f"Invalid channel: {channel}"}, status_code=400)

            if action == "sync":
                res = sync_channel(
                    channel=channel,
                    rerun_playbook=bool(body.get("rerun", False)),
                    dry_run=bool(body.get("dry_run", False)),
                )
                return self._send_json({"ok": bool(res["synced"]), "error": res.get("error"), "sync": res, "status": get_channel_status()})

            if channel:
                update_channel_settings(channel=channel)
            return self._send_json({"ok": True, "status": get_channel_status()})

        if path == "/api/brew-autoupdate":
            settings = update_brew_autoupdate_settings(
                enabled=body.get("enabled"),
                interval_seconds=body.get("interval_seconds"),
                greedy_casks=body.get("greedy_casks"),
                cleanup_prune_all=body.get("cleanup_prune_all"),
                configure_native_tap=bool(body.get("configure_native_tap", False)),
            )
            return self._send_json({"ok": True, "settings": settings})

        if path == "/api/schedule":
            if "time" in body and body["time"]:
                parsed_t = parse_time_input(body["time"])
                if not parsed_t:
                    return self._send_json({"error": f"Invalid time format: {body['time']}"}, status_code=400)
                update_schedule_in_vars(hour=parsed_t[0], minute=parsed_t[1])

            if "include_cleanup" in body:
                update_schedule_in_vars(cleanup_enabled=bool(body["include_cleanup"]))
            if "include_updates" in body:
                update_schedule_in_vars(updates_enabled=bool(body["include_updates"]))
            if "auto_pull" in body:
                update_channel_settings(auto_pull=bool(body["auto_pull"]))
            if "rerun_playbook" in body:
                update_channel_settings(rerun_playbook=bool(body["rerun_playbook"]))

            run_id = None
            if body.get("unload"):
                unload_schedule()
            elif body.get("reload"):
                cur_h, cur_m, _, _ = get_current_schedule()
                extra = {"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m}
                if body.get("async"):
                    run_id = start_playbook_async("schedule.yml", extra_vars=extra)
                else:
                    execute_playbook(
                        "schedule.yml",
                        extra_vars=extra,
                        stream_output=False,
                        channel=get_channel_status()["active_channel"],
                    )

            return self._send_json({"ok": True, "run_id": run_id, "schedule": gather_full_status()["schedule"]})

        if path == "/api/report":
            res = actions.generate_report(open_browser=False)
            if not res["ok"]:
                return self._send_json({"ok": False, "error": res["output"][-2000:]}, status_code=500)
            return self._send_json({"ok": True, "report_url": "/report", "path": res["path"]})

        self._send_json({"error": f"Unknown POST endpoint: {path}"}, status_code=404)


def launch_desktop_window(url):
    """Open the GUI as a standalone macOS app window if Chrome/Chromium is available, else default browser."""
    chrome_paths = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for cp in chrome_paths:
        if os.path.exists(cp):
            try:
                subprocess.Popen(
                    [cp, f"--app={url}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    try:
        subprocess.Popen(["open", url])
    except Exception:
        pass


def create_server(host="127.0.0.1", port=8765):
    """Create and return a ThreadingHTTPServer instance."""
    return ThreadingHTTPServer((host, port), MacSetupGUIHandler)


def start_gui_server(host="127.0.0.1", port=8765, open_browser=True):
    """Start the GUI server and optionally launch the desktop window."""
    server = create_server(host=host, port=port)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print("=" * 72)
    print("🍎 macOS Blueprint Setup & Maintenance GUI")
    print(f"🌐 Dashboard URL : {url}")
    print("💡 Press Ctrl+C to stop the GUI server.")
    print("=" * 72)

    if open_browser:
        launch_desktop_window(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 Stopping GUI server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    start_gui_server()
