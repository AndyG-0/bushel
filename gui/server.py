#!/usr/bin/env python3
"""
Local Web / Desktop GUI Server for macOS Blueprint Setup, Maintenance & Disk Suite
Provides a REST API and modern single-page dashboard with 100% CLI feature parity.
"""

import os
import sys
import json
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

from cli.main import gather_full_status
from cli.disk_scanner import get_disk_summary, get_category_sizes
from cli.catalog import (
    get_full_catalog_summary,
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
    get_last_run_status,
    get_run_history,
    get_log_content,
    execute_playbook,
)
from cli.tui import (
    get_current_schedule,
    update_schedule_in_vars,
    parse_time_input,
    PLIST_PATH,
)


class MacSetupGUIHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler serving static GUI assets and JSON API endpoints."""

    def log_message(self, fmt, *args):
        # Suppress noisy access logs during unit tests unless debug enabled
        if os.environ.get("MAC_SETUP_GUI_DEBUG"):
            super().log_message(fmt, *args)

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
            report_path = os.path.expanduser("~/.local/share/mac-os-setup/reports/latest.html")
            if not os.path.exists(report_path):
                script = os.path.join(WORKSPACE_DIR, "scripts", "generate_html_report.py")
                subprocess.run([sys.executable, script], cwd=WORKSPACE_DIR)
            return self._send_file(report_path, "text/html; charset=utf-8")

        # REST API GET endpoints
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
            tail = int(query.get("tail", ["150"])[0])
            limit = int(query.get("limit", ["25"])[0])
            return self._send_json(
                {
                    "last_run": get_last_run_status(),
                    "history": get_run_history(limit=limit),
                    "log": get_log_content(run_id=run_id, tail_lines=tail),
                }
            )

        self._send_json({"error": f"Unknown endpoint: {path}"}, status_code=404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()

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

        if path == "/api/optional/install":
            dry_run = bool(body.get("dry_run", False))
            async_run = bool(body.get("async", False))
            ch = get_channel_status()["active_channel"]
            if async_run:
                threading.Thread(
                    target=execute_playbook,
                    kwargs={
                        "playbook_name": "setup.yml",
                        "tags": ["optional"],
                        "dry_run": dry_run,
                        "stream_output": False,
                        "channel": ch,
                    },
                    daemon=True,
                ).start()
                return self._send_json({"ok": True, "status": "started"})
            rec = execute_playbook(
                "setup.yml",
                tags=["optional"],
                dry_run=dry_run,
                stream_output=False,
                channel=ch,
            )
            return self._send_json({"ok": rec["success"], "run": rec})

        if path == "/api/playbook/run":
            playbook = body.get("playbook", "setup.yml")
            tags = body.get("tags")
            dry_run = bool(body.get("dry_run", False))
            extra_vars = body.get("extra_vars")
            async_run = bool(body.get("async", False))
            ch = get_channel_status()["active_channel"]

            allowed = {"setup.yml", "cleanup.yml", "update.yml", "schedule.yml", "site.yml"}
            if not playbook.endswith(".yml"):
                playbook = f"{playbook}.yml"
            if playbook not in allowed:
                return self._send_json({"error": f"Invalid playbook: {playbook}"}, status_code=400)

            if async_run:
                threading.Thread(
                    target=execute_playbook,
                    kwargs={
                        "playbook_name": playbook,
                        "tags": tags,
                        "extra_vars": extra_vars,
                        "dry_run": dry_run,
                        "stream_output": False,
                        "channel": ch,
                    },
                    daemon=True,
                ).start()
                return self._send_json({"ok": True, "status": "started", "playbook": playbook})

            rec = execute_playbook(
                playbook,
                tags=tags,
                extra_vars=extra_vars,
                dry_run=dry_run,
                stream_output=False,
                channel=ch,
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
                return self._send_json({"ok": True, "sync": res, "status": get_channel_status()})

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

            if body.get("unload"):
                if os.path.exists(PLIST_PATH):
                    subprocess.run(["launchctl", "unload", PLIST_PATH])
            elif body.get("reload"):
                cur_h, cur_m, _, _ = get_current_schedule()
                ch = get_channel_status()["active_channel"]
                execute_playbook(
                    "schedule.yml",
                    extra_vars={"schedule_daily_hour": cur_h, "schedule_daily_minute": cur_m},
                    stream_output=False,
                    channel=ch,
                )

            return self._send_json({"ok": True, "schedule": gather_full_status()["schedule"]})

        if path == "/api/report":
            script = os.path.join(WORKSPACE_DIR, "scripts", "generate_html_report.py")
            subprocess.run([sys.executable, script], cwd=WORKSPACE_DIR)
            return self._send_json({"ok": True, "report_url": "/report"})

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
