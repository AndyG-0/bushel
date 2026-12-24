#!/usr/bin/env python3
"""
Backup & Restore REST API for the GUI (same engine as `bushel backup` / `bushel restore` and the TUI).

Long operations (run, audit, verify, restore) are background jobs. Their progress
is polled via ``GET /api/backup/job?id=…&offset=…``, which returns the same chunk
shape as ``/api/logs`` so the run drawer can tail them live.
"""

import contextlib
import io
import os
import sys
import threading
import time
import uuid

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.join(os.path.dirname(GUI_DIR), "cli")
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import backup_cli  # noqa: E402  (human summary printers)
import backup_config as bc  # noqa: E402
import backup_manager as bm  # noqa: E402
import backup_schedule as bs  # noqa: E402
import backup_setup as bsu  # noqa: E402
import doctor  # noqa: E402

JOBS = {}
_JOBS_LOCK = threading.Lock()
_PRINT_LOCK = threading.Lock()
MAX_JOBS = 20


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------
def _capture(printer, data):
    buf = io.StringIO()
    with _PRINT_LOCK, contextlib.redirect_stdout(buf):
        try:
            printer(data)
        except Exception as e:  # a summary must never fail the job
            print(f"(summary unavailable: {e})")
    return buf.getvalue()


def start_job(kind, label, fn, printer=None):
    """Run fn(progress) in a thread; returns the job id."""
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "kind": kind, "label": label, "lines": [], "status": "running", "done": False,
           "success": None, "result": None, "error": None, "started_at": bm.now_iso()}

    def progress(msg):
        job["lines"].append(str(msg) + "\n")

    def worker():
        try:
            result = fn(progress)
            job["result"] = result
            job["success"] = bool(result.get("success", result.get("ok", result.get("ready", True)))) \
                if isinstance(result, dict) else True
            if printer:
                job["lines"].append(_capture(printer, result))
        except Exception as e:
            job["error"] = str(e)
            job["success"] = False
            job["lines"].append(f"❌ {e}\n")
        job["status"] = "success" if job["success"] else "failed"
        job["done"] = True

    with _JOBS_LOCK:
        JOBS[jid] = job
        for old in sorted(JOBS.values(), key=lambda j: j["started_at"])[:-MAX_JOBS]:
            if old["done"]:
                JOBS.pop(old["id"], None)
    threading.Thread(target=worker, daemon=True).start()
    return jid


def job_chunk(jid, offset=0):
    job = JOBS.get(jid)
    if not job:
        return {"status": "unknown", "content": "", "offset": offset, "done": False}
    lines = job["lines"][offset:]
    return {"status": job["status"], "content": "".join(lines), "offset": offset + len(lines), "done": job["done"],
            "success": job["success"], "result": job["result"] if job["done"] else None, "error": job["error"],
            "kind": job["kind"]}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _cfg():
    try:
        return bc.load_config()
    except bc.ConfigError as e:
        raise ApiError(str(e))


def _save(cfg):
    try:
        bc.save_config(cfg)
    except bc.ConfigError as e:
        raise ApiError(str(e))


def overview():
    cfg = _cfg()
    st = bm.get_backup_status(cfg)
    state, _ = bm.display_state()
    return {
        "status": st,
        "config": {k: cfg[k] for k in ("machine_id", "schedule", "categories", "workspaces", "destinations")},
        "photos_library": cfg["paths"]["photos_library"],
        "photos_help": bc.PHOTOS_HELP,
        "gitignore_help": bc.GITIGNORE_HELP,
        "secrets": {"paths": cfg["secrets"]["paths"], "file_patterns": cfg["secrets"]["file_patterns"]},
        "categories": bc.category_rows(cfg),
        "excludes": bc.read_excludes() if os.path.exists(bc.get_excludes_path()) else [],
        "excludes_path": bc.get_excludes_path(),
        "config_path": bc.get_config_path(),
        "frequencies": list(bc.VALID_FREQUENCIES),
        "profiles": list(bc.VALID_PROFILES),
        "icloud_available": os.path.isdir(bc.icloud_drive_dir()),
        "onedrive_available": bool(bc.onedrive_dirs()),
        "setup": bsu.setup_checklist(cfg),
        "doctor": doctor.last_result(),
        "home": {"enabled": bool(cfg["categories"].get("home")), "limit_mb": cfg["home"]["limit_mb"],
                 "include": cfg["home"]["include"], "exclude": cfg["home"]["exclude"],
                 "undecided": bm.undecided_items(cfg, state)},
        "coverage": state.get("coverage", {}),
        "dest_kinds": list(bsu.DEST_KINDS),
        "default_names": dict(bsu.DEFAULT_NAMES),
    }


def _install_schedule(cfg):
    try:
        return bs.install(cfg)
    except (RuntimeError, OSError) as e:
        raise ApiError(f"Saved, but loading the LaunchAgent failed: {e}", 500)


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------
def handle_get(path, query):
    if path == "/api/backup":
        return overview()
    if path == "/api/backup/job":
        try:
            off = int(query.get("offset", ["0"])[0])
        except ValueError:
            off = 0
        return job_chunk(query.get("id", [""])[0], off)
    if path == "/api/backup/jobs":
        return {"jobs": [{k: j[k] for k in ("id", "kind", "label", "status", "done", "started_at")}
                         for j in JOBS.values()]}
    if path == "/api/backup/list":
        cfg = _cfg()
        name = query.get("dest", [""])[0]
        dests = [bc.get_destination(cfg, name)] if name else [d for d in cfg["destinations"] if d.get("enabled")]
        out = []
        for d in dests:
            try:
                out.append(bm.list_backups(d))
            except bm.BackupError as e:
                out.append({"destination": d["name"], "error": str(e), "machines": []})
        return {"backups": out}
    if path == "/api/backup/doctor":
        return {"result": doctor.last_result()}
    if path == "/api/restore/browse":
        import restore_manager as rm

        cfg = _cfg()
        arg = {k: query.get(k, [""])[0] for k in ("source", "machine", "category", "path")}
        try:
            return rm.browse(cfg, rm.resolve_source(cfg, arg["source"] or None), arg["machine"] or None,
                             arg["category"] or None, arg["path"])
        except (bm.BackupError, rm.RestoreError) as e:
            raise ApiError(str(e))
    if path == "/api/backup/schedule/log":
        return bs.read_log(lines=int(query.get("lines", ["60"])[0] or 60))
    if path == "/api/backup/setup":
        cfg = _cfg()
        out = {"checklist": bsu.setup_checklist(cfg), "existing": []}
        if query.get("scan", ["0"])[0] in ("1", "true"):
            for d in cfg["destinations"]:
                if d.get("enabled", True):
                    out["existing"].append({"destination": d["name"], "machines": bsu.existing_backups(d)})
        return out
    if path == "/api/backup/secrets":
        cfg = _cfg()
        return {"passphrase_set": bm.has_passphrase(cfg["secrets"]["keychain_service"])}
    return None


def handle_post(path, body):
    body = body or {}
    if path == "/api/backup/run":
        cfg = _cfg()
        dests = body.get("dest") or None
        cats = body.get("categories") or None
        dry = bool(body.get("dry_run"))
        label = f"Backup{' (dry-run)' if dry else ''}{' → ' + ', '.join(dests) if dests else ''}"
        jid = start_job("backup", label, lambda p: bm.run_backup(cfg, dest_names=dests, categories=cats, dry_run=dry,
                                                                  progress=p), backup_cli._human_run)
        return {"ok": True, "job_id": jid, "label": label}

    if path == "/api/backup/audit":
        cfg = _cfg()
        sizes = bool(body.get("include_sizes", True))
        jid = start_job("audit", "Migration audit",
                        lambda p: bsu.run_audit(cfg, include_sizes=sizes, progress=p), backup_cli._human_audit)
        return {"ok": True, "job_id": jid, "label": "Migration audit"}

    if path == "/api/backup/verify":
        cfg = _cfg()
        names = body.get("dest") or [d["name"] for d in cfg["destinations"] if d.get("enabled")]
        if not names:
            raise ApiError("No destinations configured.")

        def verify(p):
            res = []
            for n in names:
                try:
                    res.append(bm.verify_destination(cfg, bc.get_destination(cfg, n), checksum=bool(body.get("checksum")),
                                                     progress=p))
                except (bm.BackupError, bc.ConfigError) as e:
                    res.append({"name": n, "ok": False, "error": str(e)})
            return {"success": all(r.get("ok") for r in res), "results": res}

        jid = start_job("verify", "Verify backup", verify, lambda r: backup_cli._human_verify(r["results"]))
        return {"ok": True, "job_id": jid, "label": "Verify backup"}

    if path == "/api/backup/doctor":
        cfg = _cfg()
        jid = start_job("doctor", "Doctor", lambda p: {**doctor.run(cfg, progress=p), "success": True},
                        doctor.print_human)
        return {"ok": True, "job_id": jid, "label": "Doctor"}

    if path == "/api/backup/home":
        cfg = _cfg()
        action = body.get("action")
        if action == "scan":
            def human(r):
                print(f"{r['files']:,} files, {bm.human_bytes(r['bytes'])}; {len(r['secrets'])} private file(s) go to "
                      f"the encrypted bundle")
                for u in r["undecided"]:
                    print(f"  needs a decision: ~/{u['path']} ({bm.human_bytes(u['bytes'])})")

            jid = start_job("home", "Scan home folder", lambda p: bm.scan_home(cfg, progress=p), human)
            return {"ok": True, "job_id": jid, "label": "Scan home folder"}
        try:
            if action in ("include", "exclude"):
                if not body.get("items"):
                    raise ApiError("Which item?")
                bc.decide_home(cfg, body["items"], action == "include")
            elif action in ("enable", "disable"):
                bc.set_categories(cfg, ["home"], action == "enable")
            else:
                raise ApiError("action must be scan, include, exclude, enable or disable")
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        return {"ok": True, "backup": overview()}

    if path == "/api/backup/setup":
        run = body.get("run") or "none"
        if run not in bsu.RUN_CHOICES:
            raise ApiError(f"run must be one of {', '.join(bsu.RUN_CHOICES)}")
        pw = body.get("passphrase")
        if pw and "confirm" in body and pw != body.get("confirm"):
            raise ApiError("Passphrases don't match.")
        plan = {k: body[k] for k in ("destinations", "categories", "workspaces", "photos_library", "passphrase", "disable_secrets",
                                     "schedule") if body.get(k) not in (None, "", [], {})}
        try:
            res = bsu.apply_setup(plan, install_schedule=bool(body.get("install_schedule", True)))
        except bsu.SetupError as e:
            raise ApiError(str(e))
        out = {"ok": True, "applied": res, "backup": overview()}
        if run != "none":
            label = f"First backup{' (dry-run)' if run == 'dry' else ''}"
            out["job_id"] = start_job("backup", label, lambda p: bm.run_backup(dry_run=run == "dry", progress=p),
                                      backup_cli._human_run)
            out["label"] = label
        return out

    if path == "/api/backup/dest" and body.get("action") == "probe":
        try:
            d = bsu.build_destination(body)
        except bsu.SetupError as e:
            raise ApiError(str(e))
        # notify: someone is at the GUI, so allow time for the macOS sign-in window
        r = bsu.test_destination(d, notify=lambda m: None, scan=True)
        return {"ok": True, "test": r, "destination": d, "existing": r.pop("machines", [])}

    if path == "/api/backup/dest":
        cfg = _cfg()
        action = body.get("action")
        name = (body.get("name") or "").strip()
        try:
            if action == "add":
                d = bc.make_destination(name, body.get("type"), body.get("target") or None,
                                        profile=body.get("profile") or None,
                                        keep_changed_days=body.get("keep_changed_days"))
                bc.add_destination(cfg, d)
            elif action == "remove":
                bc.remove_destination(cfg, name)
            elif action in ("enable", "disable"):
                bc.update_destination(cfg, name, enabled=action == "enable")
            elif action == "set":
                bc.update_destination(cfg, name, profile=body.get("profile"),
                                      keep_changed_days=body.get("keep_changed_days"),
                                      url=body.get("url"), path=body.get("path"))
            elif action == "test":
                return {"ok": True, "test": bsu.test_destination(bc.get_destination(cfg, name),
                                                                notify=lambda m: None)}
            else:
                raise ApiError("action must be add, remove, enable, disable, set, test or probe")
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        return {"ok": True, "backup": overview()}

    if path == "/api/backup/schedule":
        cfg = _cfg()
        try:
            bc.apply_schedule(cfg, frequency=body.get("frequency"), time=body.get("time"),
                              weekday=body.get("weekday"), catch_up=body.get("catch_up"),
                              require_ac_power=body.get("require_ac_power"), enabled=body.get("enabled"),
                              priority=body.get("priority"))
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        res = _install_schedule(cfg) if body.get("install", True) else None
        return {"ok": True, "install": res, "backup": overview()}

    if path == "/api/backup/schedule/install":
        return {"ok": True, "install": _install_schedule(_cfg())}

    if path == "/api/backup/categories":
        cfg = _cfg()
        try:
            for cid, on in (body.get("categories") or {}).items():
                bc.set_categories(cfg, [cid], bool(on))
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        return {"ok": True, "categories": bc.category_rows(cfg)}

    if path == "/api/backup/workspaces":
        cfg = _cfg()
        try:
            bc.apply_workspaces(cfg, respect_gitignore=body.get("respect_gitignore"),
                                ignore_file=body.get("ignore_file"), roots=body.get("roots"))
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        return {"ok": True, "workspaces": cfg["workspaces"]}

    if path == "/api/backup/photos":
        cfg = _cfg()
        try:
            bc.apply_photos(cfg, body.get("mode"))
        except bc.ConfigError as e:
            raise ApiError(str(e))
        _save(cfg)
        return {"ok": True, "photos_library": cfg["paths"]["photos_library"]}

    if path == "/api/backup/excludes":
        bc.ensure_excludes_file()
        if body.get("reset"):
            os.remove(bc.get_excludes_path())
            bc.ensure_excludes_file()
        elif isinstance(body.get("patterns"), list):
            bc.write_excludes([str(p).strip() for p in body["patterns"] if str(p).strip()])
        else:
            raise ApiError("Provide 'patterns' (list) or 'reset': true")
        return {"ok": True, "excludes": bc.read_excludes()}

    if path == "/api/backup/passphrase":
        cfg = _cfg()
        pw = body.get("passphrase") or ""
        if pw != (body.get("confirm") if "confirm" in body else pw):
            raise ApiError("Passphrases don't match.")
        try:
            bm.set_passphrase(cfg["secrets"]["keychain_service"], pw)
        except bm.BackupError as e:
            raise ApiError(str(e))
        return {"ok": True, "passphrase_set": True}

    if path == "/api/restore/paths":
        import restore_manager as rm

        cfg = _cfg()
        try:
            source = rm.resolve_source(cfg, body.get("source") or None)
        except (bc.ConfigError, bm.BackupError) as e:
            raise ApiError(str(e))
        paths = body.get("paths")
        if not isinstance(paths, list) or not paths:
            raise ApiError("Provide 'paths' (list)")
        dry = bool(body.get("dry_run", True))
        label = f"Restore {len(paths)} item(s){' (dry-run)' if dry else ''}"
        jid = start_job("restore", label, lambda p: rm.restore_paths(
            cfg, source, body.get("category"), paths, machine_id=body.get("machine") or None,
            to=body.get("to") or None, dry_run=dry, overwrite=bool(body.get("overwrite")), progress=p),
            rm.print_paths_human)
        return {"ok": True, "job_id": jid, "label": label}

    if path == "/api/restore":
        import restore_manager as rm

        cfg = _cfg()
        try:
            source = rm.resolve_source(cfg, body.get("source") or None)
        except (bc.ConfigError, bm.BackupError) as e:
            raise ApiError(str(e))
        dry = bool(body.get("dry_run", True))
        cats = body.get("categories") or None
        passphrase = body.get("passphrase") or bm.get_passphrase(cfg["secrets"]["keychain_service"])
        label = f"Restore{' plan (dry-run)' if dry else ''}"
        jid = start_job("restore", label, lambda p: rm.restore(
            cfg, source, machine_id=body.get("machine") or None, categories=cats, dry_run=dry,
            passphrase=passphrase, skip_secrets=bool(body.get("skip_secrets")) or (not dry and not passphrase),
            install_software=bool(body.get("install_software", True)), overwrite=bool(body.get("overwrite")),
            progress=p), rm.print_human)
        return {"ok": True, "job_id": jid, "label": label}

    return None


def dispatch(method, path, query=None, body=None):
    """Returns (data, status) or None when the path is not a backup endpoint."""
    if not (path.startswith("/api/backup") or path == "/api/restore" or path.startswith("/api/restore/")):
        return None
    try:
        data = handle_get(path, query or {}) if method == "GET" else handle_post(path, body)
    except ApiError as e:
        return {"error": str(e)}, e.status
    except bc.ConfigError as e:
        return {"error": str(e)}, 400
    if data is None:
        return {"error": f"Unknown endpoint: {path}"}, 404
    return data, 200


def wait_for_job(jid, timeout=60):
    """Test helper: block until a job finishes."""
    end = time.time() + timeout
    while time.time() < end:
        if JOBS.get(jid, {}).get("done"):
            return JOBS[jid]
        time.sleep(0.05)
    raise TimeoutError(jid)
