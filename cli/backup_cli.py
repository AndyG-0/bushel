#!/usr/bin/env python3
"""
`bushel backup ...` and `bushel restore ...` subcommands.

Registered from cli/main.py via ``register(subparsers, common, helpers)``. The
output helpers (emit/info/CLIError/…) are injected so this module never has to
import ``main`` (which runs as ``__main__``).
"""

import getpass
import os
import shlex
import subprocess
import sys

import backup_config as bc
import backup_manager as bm
import backup_schedule as bs
import backup_setup as bsu
import doctor

H = {}  # injected helpers: emit, info, err, CLIError, output_mode, is_quiet, split, EXIT_*


def _h(name):
    return H[name]


def _usage(msg):
    return _h("CLIError")(msg, _h("EXIT_USAGE"))


def _progress(args):
    """Progress lines: human mode → stdout, plain/json → stderr (keeps stdout parseable)."""
    if _h("is_quiet")(args):
        return None
    mode = _h("output_mode")(args)
    stream = sys.stdout if mode == "human" else sys.stderr

    def say(msg):
        print(msg, file=stream, flush=True)

    return say


def _load(create=True):
    try:
        return bc.load_config(create=create)
    except bc.ConfigError as e:
        raise _usage(str(e))


def _save(cfg):
    try:
        bc.save_config(cfg)
    except bc.ConfigError as e:
        raise _usage(str(e))


def _on_off(v):
    return None if v is None else v == "on"


def _yes(b):
    return "✅" if b else "❌"


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------
def _human_status(s):
    print("=" * 78)
    print(f"💾 Bushel Backup — machine '{s['machine_id']}'")
    print("=" * 78)
    if s.get("config_error"):
        print(f"❌ Config error: {s['config_error']}")
    sch = s["schedule"]
    print(f"Config            : {s['config_path']}")
    print(f"Schedule          : {sch['description']}  "
          f"(LaunchAgent {'🟢 loaded' if sch['loaded'] else '🔴 not loaded'})")
    print(f"Secrets passphrase: {'🔑 stored in Keychain' if s['passphrase_set'] else '⚠️  not set'}")
    cats = ", ".join(c for c, on in s["categories"].items() if on) or "none"
    print(f"Categories        : {cats}")
    ws = s["workspaces"]
    print(f"Workspaces        : {', '.join(ws['roots'])}  (gitignore {'on' if ws['respect_gitignore'] else 'off'}, "
          f"ignore file {ws['ignore_file']})")
    print("-" * 78)
    if not s["destinations"]:
        print("No destinations yet. Add one, e.g.:")
        print("  bushel backup dest add nas --type smb --url smb://<host>/<share>/Bushel")
        print("  bushel backup dest add usb --type folder --path /Volumes/<Drive>/Bushel")
        print("  bushel backup dest add cloud --type icloud        (essentials profile)")
    for d in s["destinations"]:
        badge = {"ok": "✅", "partial": "⚠️ ", "failed": "❌", "unavailable": "📴", "never": "⚪"}.get(d["status"], "•")
        print(f"{badge} {d['name']:<12} {d['type']:<6} {d['profile']:<10} {'enabled ' if d['enabled'] else 'disabled'} "
              f"last ok: {d['last_success'] or 'never'}{'  (due)' if d['due'] else ''}")
        print(f"   {d['target']}")
        if d["status"] not in ("ok", "never") and d["message"]:
            print(f"   {d['message']}")
    for u in s.get("undecided", []):
        print(f"❓ Needs a decision: {u['path']} ({bm.human_bytes(u['bytes'])}) is not backed up. "
              f"bushel backup home include|exclude {shlex.quote(u['path'])}")
    if not s.get("home_enabled", True):
        print("💡 The rest of your home folder is not backed up. Preview: bushel backup home scan; "
              "turn it on: bushel backup home enable")
    if s.get("state_source") == "installed Bushel":
        print("ℹ️  Run history shown is the installed Bushel's; this is a development checkout.")
    if s.get("running"):
        print("🔄 A backup is running right now.")
    print("=" * 78)


def cmd_backup_status(args):
    s = bm.get_backup_status(_load())
    _h("emit")(args, s, human=_human_status)
    return _h("EXIT_OK")


# --------------------------------------------------------------------------
# run / verify / list / audit
# --------------------------------------------------------------------------
def _human_run(r):
    if r.get("message") and not r["destinations"]:
        print(f"ℹ️  {r['message']}")
        return
    print("=" * 78)
    print(f"💾 Backup {'dry run ' if r['dry_run'] else ''}finished ({r['machine_id']})")
    for d in r["destinations"]:
        print(f"{'✅' if d['status'] == 'ok' else '⚠️ '} {d['name']}: {d['status']} — {d['message']} "
              f"({d.get('duration_seconds', 0)}s)")
        for cat, st in d.get("categories", {}).items():
            line = f"   {cat:<14} {st.get('files', 0):>7} files {bm.human_bytes(st.get('bytes')):>10}"
            if "copied" in st:
                line += f"  copied {st['copied']} ({bm.human_bytes(st.get('copied_bytes'))}), removed {st.get('removed', 0)}"
            if st.get("status"):
                line += f"  [{st['status']}{(' ' + st['bundle']) if st.get('bundle') else ''}]"
            print(line)
            for n in st.get("notes", []):
                print(f"      note: {n}")
            for e in st.get("error_samples", [])[:5]:
                print(f"      error: {e}")
            if st.get("message"):
                print(f"      {st['message']}")
    print("=" * 78)


def cmd_backup_run(args):
    cfg = _load()
    try:
        r = bm.run_backup(
            cfg,
            dest_names=_h("split")(args.dest) or None,
            categories=_h("split")(args.category) or None,
            dry_run=args.dry_run,
            scheduled=args.scheduled,
            progress=_progress(args),
        )
    except bc.ConfigError as e:
        raise _usage(str(e))
    except bm.BackupBusy as e:
        if args.scheduled:
            _h("info")(args, f"ℹ️  {e}")
            return _h("EXIT_OK")
        raise _h("CLIError")(str(e), _h("EXIT_FAILURE"))
    if args.scheduled:
        _scheduled_alerts(cfg, args)
        if r.get("message") == "Nothing due.":
            return _h("EXIT_OK")  # checked hourly; logging each check would bury the real runs
    _h("emit")(args, r, human=_human_run)
    if args.scheduled:
        # A missed destination is retried on the next hourly tick; don't make launchd think we crashed.
        return _h("EXIT_OK")
    return _h("EXIT_OK") if r["success"] else _h("EXIT_FAILURE")


def _scheduled_alerts(cfg, args):
    if bm.is_running():
        return  # that run owns the state file and raises its own alerts
    try:
        state = bm.load_state()
        before = state.get("alerts")
        doctor.alerts(cfg, state)
        if state.get("alerts") != before:
            bm.save_state(state)
    except Exception as e:  # a failed alert must never fail a backup
        _h("err")(f"could not send alerts: {e}")


def cmd_doctor(args):
    if args.no_alerts or args.alerts:
        cfg = _load()
        cfg["alerts"]["enabled"] = bool(args.alerts)
        _save(cfg)
        _h("info")(args, f"Backup alerts {'on' if args.alerts else 'off'}")
        return _h("EXIT_OK")
    res = doctor.run(destinations=not args.quick, progress=_progress(args))
    _h("emit")(args, res, human=doctor.print_human, plain=_plain_doctor)
    return res["exit_code"]


def _plain_doctor(res):
    for c in res["checks"]:
        print("\t".join((c["status"], c["id"], c["detail"], c["fix"])))


def _dest_list(cfg, names):
    names = _h("split")(names)
    try:
        return [bc.get_destination(cfg, n) for n in names] if names else \
            [d for d in cfg["destinations"] if d.get("enabled", True)]
    except bc.ConfigError as e:
        raise _usage(str(e))


def _human_verify(rs):
    for r in rs:
        if r.get("error"):
            print(f"❌ {r['name']}: {r['error']}")
            continue
        bad = r.get("unreadable", 0)
        head = "in sync" if r["ok"] else f"{r['problems']} problem(s)"
        print(f"{'✅' if r['ok'] else '⚠️ '} {r['name']}: {head}"
              + (f", {bad} location(s) could not be read" if bad else "")
              + (f" (last backup {r['last_backup']})" if r.get("last_backup") else ""))
        for cat, c in r["categories"].items():
            print(f"   {cat:<14} {c['files']:>7} files  missing {c['missing_or_changed']}  "
                  f"edited since {c['changed_since_backup']}  extra {c['extra']}  checksum {c['checksum_mismatch']}")
            for u in c.get("unreadable", [])[:5]:
                print(f"      could not read: {u}")
            for smp in c["samples"][:5] + c.get("error_samples", []):
                print(f"      {smp}")
        print(f"   secrets bundles: {', '.join(r.get('secrets_bundles', [])) or 'none'}")


def _plain_verify(rs):
    """One tab-separated line per category: destination, category, files, missing, edited, extra, checksum, unreadable."""
    for r in rs:
        if r.get("error"):
            print(f"{r['name']}\terror\t{r['error']}")
            continue
        for cat, c in r["categories"].items():
            print("\t".join(str(x) for x in (r["name"], cat, c["files"], c["missing_or_changed"],
                                             c["changed_since_backup"], c["extra"], c["checksum_mismatch"],
                                             len(c["unreadable"]))))
        print(f"{r['name']}\tresult\t{'ok' if r['ok'] else 'problems'}")


def cmd_backup_verify(args):
    cfg = _load()
    dests = _dest_list(cfg, args.dest)
    if not dests:
        raise _usage("No destinations configured.")
    results = []
    for d in dests:
        try:
            results.append(bm.verify_destination(cfg, d, checksum=args.checksum, progress=_progress(args)))
        except bm.BackupError as e:
            results.append({"name": d["name"], "ok": False, "error": str(e)})

    _h("emit")(args, results, human=_human_verify, plain=_plain_verify)
    return _h("EXIT_OK") if all(r.get("ok") for r in results) else _h("EXIT_FAILURE")


def cmd_backup_list(args):
    cfg = _load()
    dests = _dest_list(cfg, args.dest)
    out = []
    for d in dests:
        try:
            out.append(bm.list_backups(d))
        except bm.BackupError as e:
            out.append({"destination": d["name"], "error": str(e), "machines": []})

    def human(rs):
        for r in rs:
            if r.get("error"):
                print(f"❌ {r['destination']}: {r['error']}")
                continue
            print(f"📁 {r['destination']}  ({r['base']})")
            if not r["machines"]:
                print("   (no backups yet)")
            for m in r["machines"]:
                total = sum(c.get("bytes", 0) for c in m["categories"].values())
                print(f"   🖥  {m['machine_id']:<24} {m['created_at'] or '?':<26} {m['profile'] or '':<10} "
                      f"{bm.human_bytes(total):>9}  history: {len(m['history'])}  secrets: {len(m['secrets_bundles'])}")

    _h("emit")(args, out, human=human)
    return _h("EXIT_OK")


def _human_audit(r):
    print("=" * 78)
    print("🔎 Migration readiness audit")
    print("=" * 78)
    issues = r["repos_with_issues"]
    print(f"Git repositories: {len(r['repos'])} found, {len(issues)} with unsaved work")
    for h in issues:
        print(f"   ⚠️  {h['path']:<40} {', '.join(h['issues'])}")
    if r["non_git_folders"]:
        print(f"Folders that are not git repos (backed up as files): {', '.join(r['non_git_folders'])}")
    a = r["applications"]
    print(f"Applications: {a['counts']['homebrew']} Homebrew, {a['counts']['app_store']} App Store, "
          f"{a['counts']['manual']} manual")
    for app in a["manual"]:
        print(f"   🧩 {app['name']} {app.get('version', '')}  ({app.get('bundle_id', '')})")
    if "sizes" in r:
        print("Estimated selection:")
        for c, v in r["sizes"].items():
            print(f"   {c:<14} {v['files']:>8} files {bm.human_bytes(v['bytes']):>10}")
            for n in v.get("notes", []):
                print(f"      note: {n}")
        est = r["estimated_bytes"]
        print(f"   total: full {bm.human_bytes(est['full'])}, essentials {bm.human_bytes(est['essentials'])}")
        print(f"Secret files → encrypted bundle: {len(r['secret_files'])}")
        if r["largest_files"]:
            print("Largest selected files:")
            for f in r["largest_files"][:8]:
                print(f"   {bm.human_bytes(f['bytes']):>10}  {f['path']}")
    print("-" * 78)
    if r["warnings"]:
        for w in r["warnings"]:
            print(f"⚠️  {w}")
    else:
        print("✅ Ready to migrate.")
    print("=" * 78)


def cmd_backup_audit(args):
    r = bsu.run_audit(_load(), include_sizes=not args.no_sizes, progress=_progress(args))
    _h("emit")(args, r, human=_human_audit)
    return _h("EXIT_OK") if r["ready"] else _h("EXIT_FAILURE")


# --------------------------------------------------------------------------
# config / categories / workspaces / excludes
# --------------------------------------------------------------------------
def cmd_backup_config(args):
    if args.action == "init":
        path = bc.init_config(force=args.force)
        bc.ensure_excludes_file()
        _h("emit")(args, {"config_path": path, "excludes_path": bc.get_excludes_path()},
                   human=lambda d: print(f"✅ {d['config_path']}\n✅ {d['excludes_path']}"))
        return _h("EXIT_OK")
    if args.action == "path":
        _h("emit")(args, {"config_path": bc.get_config_path(), "excludes_path": bc.get_excludes_path()})
        return _h("EXIT_OK")
    if args.action == "edit":
        _load()
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        rc = subprocess.call([editor, bc.get_config_path()])
        _load()  # validate after editing
        return rc
    cfg = _load()

    def human(c):
        with open(bc.get_config_path(), "r", encoding="utf-8") as f:
            print(f.read(), end="")

    _h("emit")(args, cfg, human=human)
    return _h("EXIT_OK")


def cmd_backup_category(args):
    cfg = _load()
    ids = _h("split")(args.ids)
    if args.action in ("enable", "disable"):
        try:
            bc.set_categories(cfg, ids, args.action == "enable")
        except bc.ConfigError as e:
            raise _usage(str(e))
        _save(cfg)
    rows = bc.category_rows(cfg)

    def human(rs):
        for r in rs:
            print(f"{_yes(r['enabled'])} {r['id']:<14} {r['label']}{'  [essentials]' if r['essential'] else ''}")

    def plain(rs):
        for r in rs:
            print(f"{r['id']}\t{'true' if r['enabled'] else 'false'}")

    _h("emit")(args, rows, human=human, plain=plain)
    return _h("EXIT_OK")


def _human_home(r):
    print(f"Home folder backup: {'on' if r['enabled'] else 'off'}  "
          f"(undecided items over {bm.human_bytes(r['limit_mb'] << 20)} are not copied)")
    scan = r.get("scan")
    if scan:
        print(f"Would back up {scan['files']} files, {bm.human_bytes(scan['bytes'])}, "
              f"and put {len(scan['secrets'])} file(s) in the encrypted bundle:")
        for i in scan["items"]:
            print(f"   {bm.human_bytes(i['bytes']):>10} {i['files']:>8}  {i['path']}")
        for p in scan["unreadable"]:
            print(f"   ⚠️  could not read {p}")
    for u in r["undecided"]:
        print(f"❓ Needs a decision: {u['path']}  {bm.human_bytes(u['bytes'])}, {u['files']} files")
    for k in ("include", "exclude"):
        if r[k]:
            print(f"Always {k}d: {', '.join(r[k])}")


def cmd_backup_home(args):
    cfg = _load()
    if args.action in ("include", "exclude"):
        if not args.items:
            raise _usage(f"Which item? e.g. bushel backup home {args.action} FOLDER")
        try:
            bc.decide_home(cfg, args.items, args.action == "include")
        except bc.ConfigError as e:
            raise _usage(str(e))
        _save(cfg)
    elif args.items:
        raise _usage(f"'{args.action}' takes no items")
    elif args.action in ("enable", "disable"):
        _save(bc.set_categories(cfg, ["home"], args.action == "enable"))
    out = {"enabled": bool(cfg["categories"]["home"]), "limit_mb": cfg["home"]["limit_mb"],
           "include": cfg["home"]["include"], "exclude": cfg["home"]["exclude"]}
    if args.action == "scan":
        out["scan"] = bm.scan_home(cfg, progress=_progress(args))
        out["undecided"] = out["scan"]["undecided"]
    else:
        out["undecided"] = bm.undecided_items(cfg, bm.display_state()[0])
    _h("emit")(args, out, human=_human_home)
    return _h("EXIT_OK")


def cmd_backup_workspaces(args):
    cfg = _load()
    try:
        changed = bc.apply_workspaces(cfg, respect_gitignore=_on_off(args.gitignore), ignore_file=args.ignore_file,
                                      add_roots=args.add_root, remove_roots=args.remove_root)
    except bc.ConfigError as e:
        raise _usage(str(e))
    if changed:
        _save(cfg)
    ws = cfg["workspaces"]

    def human(w):
        print(f"Roots            : {', '.join(w['roots']) or '(none)'}")
        print(f"Respect .gitignore: {'on' if w['respect_gitignore'] else 'off'}")
        print(f"Per-folder ignore : {w['ignore_file']}")
        print(f"Dependency list   : {bc.get_excludes_path()}")
        print(f"\n.gitignore (on = Yes, off = No): {bc.GITIGNORE_HELP}")

    _h("emit")(args, ws, human=human)
    return _h("EXIT_OK")


def cmd_backup_photos(args):
    cfg = _load()
    if args.mode and bc.apply_photos(cfg, args.mode):
        _save(cfg)
    out = {"photos_library": cfg["paths"]["photos_library"], "help": bc.PHOTOS_HELP}
    _h("emit")(args, out, human=lambda o: print(f"🖼  Photos library: {o['photos_library']}\n   {o['help']}"))
    return _h("EXIT_OK")


def cmd_backup_excludes(args):
    bc.ensure_excludes_file()
    pats = bc.read_excludes()
    if args.action == "add":
        for p in args.patterns:
            if p not in pats:
                pats.append(p)
        bc.write_excludes(pats)
    elif args.action == "remove":
        missing = [p for p in args.patterns if p not in pats]
        if missing:
            raise _usage(f"Not in the excludes list: {', '.join(missing)}")
        pats = [p for p in pats if p not in args.patterns]
        bc.write_excludes(pats)
    elif args.action == "reset":
        os.remove(bc.get_excludes_path())
        bc.ensure_excludes_file()
        pats = bc.read_excludes()
    elif args.action == "path":
        _h("emit")(args, {"excludes_path": bc.get_excludes_path()})
        return _h("EXIT_OK")
    _h("emit")(args, pats, human=lambda ps: print("\n".join(ps)), plain=lambda ps: print("\n".join(ps)))
    return _h("EXIT_OK")


# --------------------------------------------------------------------------
# destinations
# --------------------------------------------------------------------------
def cmd_backup_dest(args):
    cfg = _load()
    a = args.action
    if a == "add":
        if not args.name:
            raise _usage("Usage: bushel backup dest add NAME --type smb|folder|icloud|onedrive [--url URL|--path PATH]")
        try:
            d = bc.make_destination(args.name, args.type, args.url or args.path, profile=args.profile,
                                    keep_changed_days=args.keep_days)
            bc.add_destination(cfg, d)
        except bc.ConfigError as e:
            raise _usage(str(e))
        _save(cfg)
        _h("info")(args, f"✅ Added destination '{d['name']}' ({d['profile']}). "
                         f"Test it with: bushel backup dest test {d['name']}")
    elif a in ("remove", "enable", "disable", "test", "set"):
        if not args.name:
            raise _usage(f"Usage: bushel backup dest {a} NAME")
        try:
            d = bc.get_destination(cfg, args.name)
        except bc.ConfigError as e:
            raise _usage(str(e))
        if a == "remove":
            bc.remove_destination(cfg, args.name)
            _save(cfg)
            _h("info")(args, f"🗑  Removed '{args.name}' from the config (backed-up files were left in place).")
        elif a in ("enable", "disable"):
            d["enabled"] = a == "enable"
            _save(cfg)
        elif a == "set":
            try:
                bc.update_destination(cfg, args.name, profile=args.profile, keep_changed_days=args.keep_days,
                                      url=args.url, path=args.path)
            except bc.ConfigError as e:
                raise _usage(str(e))
            _save(cfg)
        else:
            r = bsu.test_destination(d, notify=lambda m: print(f"⏳ {m}", file=sys.stderr, flush=True))

            def human(x):
                if x["ok"]:
                    print(f"✅ {x['name']}: {x['message']} at {x['base']} — {bm.human_bytes(x['free_bytes'])} free "
                          f"({x['seconds']}s)")
                else:
                    print(f"❌ {x['name']}: {x['message']}")

            _h("emit")(args, r, human=human)
            return _h("EXIT_OK") if r["ok"] else _h("EXIT_ENV")
    rows = bm.get_backup_status(cfg)["destinations"]

    def human(rs):
        if not rs:
            print("No destinations configured.")
        for r in rs:
            print(f"{_yes(r['enabled'])} {r['name']:<12} {r['type']:<6} {r['profile']:<10} "
                  f"keep {r['keep_changed_days']}d  {r['target']}")

    def plain(rs):
        for r in rs:
            print("\t".join(str(r[k]) for k in ("name", "type", "profile", "enabled", "target")))

    _h("emit")(args, rows, human=human, plain=plain)
    return _h("EXIT_OK")


# --------------------------------------------------------------------------
# schedule
# --------------------------------------------------------------------------
def cmd_backup_schedule(args):
    if args.action == "log":
        log = bs.read_log(lines=args.lines)
        _h("emit")(args, log, human=lambda d: print(d["content"] or f"No log yet at {d['log_file']}", end=""),
                   plain=lambda d: print(d["content"], end=""))
        return _h("EXIT_OK")
    cfg = _load()
    sch = cfg["schedule"]
    changed = False
    try:
        if args.action == "set":
            if not any(v is not None for v in (args.frequency, args.time, args.weekday, args.catch_up, args.ac_power,
                                              args.priority)):
                raise bc.ConfigError("Nothing to set (use --frequency, --time, --weekday, --catch-up, --ac-power, --priority).")
            bc.apply_schedule(cfg, frequency=args.frequency, time=args.time, weekday=args.weekday,
                              catch_up=_on_off(args.catch_up), require_ac_power=_on_off(args.ac_power),
                              priority=args.priority)
            changed = True  # always (re)install after an explicit set
        elif args.action in ("enable", "disable"):
            bc.apply_schedule(cfg, enabled=args.action == "enable")
            changed = True
    except bc.ConfigError as e:
        raise _usage(str(e))
    if changed:
        _save(cfg)
    rc = _h("EXIT_OK")
    result = None
    if changed or args.action == "install":
        try:
            result = bs.install(cfg)
        except (RuntimeError, OSError) as e:
            _h("err")(str(e))
            rc = _h("EXIT_ENV")
    out = dict(sch, description=bs.describe(sch), installed=bs.is_installed(), loaded=bs.is_loaded(),
               plist=bs.PLIST_PATH, log_file=bs.LOG_PATH)
    if result:
        out["result"] = result

    def human(s):
        print(f"⏰ Backup schedule: {s['description']}")
        print(f"   LaunchAgent {bs.LABEL}: {'🟢 loaded' if s['loaded'] else '🔴 not loaded'}"
              f"{'' if s['installed'] else ' (not installed — run `bushel backup schedule install`)'}")
        print(f"   Catch-up missed runs: {'on' if s['catch_up'] else 'off'}   "
              f"Require AC power: {'on' if s['require_ac_power'] else 'off'}   "
              f"Priority: {s['priority']}")
        print(f"   Log: {s['log_file']}")

    _h("emit")(args, out, human=human)
    return rc


# --------------------------------------------------------------------------
# secrets
# --------------------------------------------------------------------------
def _read_new_passphrase(args):
    if args.stdin:
        pw = sys.stdin.readline().rstrip("\n")
    else:
        if not sys.stdin.isatty():
            raise _usage("No terminal for a passphrase prompt; pipe it with --stdin.")
        pw = getpass.getpass("New secrets passphrase (min 12 chars): ")
        if pw != getpass.getpass("Repeat passphrase: "):
            raise _usage("Passphrases don't match.")
    return pw


def cmd_backup_secrets(args):
    cfg = _load()
    svc = cfg["secrets"]["keychain_service"]
    if args.action == "set-passphrase":
        pw = _read_new_passphrase(args)
        try:
            bm.set_passphrase(svc, pw)
        except bm.BackupError as e:
            raise _usage(str(e))
        _h("info")(args, "🔑 Stored in your login Keychain.\n"
                         "⚠️  Save this passphrase in a password manager too — the new Mac needs it to restore.")
        _h("emit")(args, {"passphrase_set": True}, human=lambda d: None)
        return _h("EXIT_OK")
    if args.action == "list":
        import tempfile
        staging = tempfile.mkdtemp(prefix="bushel-secrets-list-")
        try:
            plan = bm.build_plan(cfg, ["secrets"], staging, progress=_progress(args))
        finally:
            import shutil
            shutil.rmtree(staging, ignore_errors=True)
        files = [{"path": e.rel, "bytes": e.size} for e in plan["categories"]["secrets"]["entries"]]
        _h("emit")(args, files, human=lambda fs: print("\n".join(f"🔐 {f['path']}" for f in fs) or "No secret files found."),
                   plain=lambda fs: print("\n".join(f["path"] for f in fs)))
        return _h("EXIT_OK")
    st = {"keychain_service": svc, "passphrase_set": bm.has_passphrase(svc),
          "file_patterns": cfg["secrets"]["file_patterns"], "paths": cfg["secrets"]["paths"]}
    _h("emit")(args, st, human=lambda d: print(
        f"Passphrase: {'🔑 stored in Keychain' if d['passphrase_set'] else '⚠️  not set (bushel backup secrets set-passphrase)'}\n"
        f"Paths     : {', '.join(d['paths'])}\nPatterns  : {', '.join(d['file_patterns'])}"))
    return _h("EXIT_OK")


# --------------------------------------------------------------------------
# setup wizard
# --------------------------------------------------------------------------
def _human_setup(out):
    res = out["applied"]
    print(f"✅ Saved {res['config_path']} (destinations: {', '.join(res['destinations'])})")
    print(f"   Schedule: {res['schedule']['description']}{' — loaded' if res['schedule'].get('loaded') else ''}")
    for w in res["warnings"]:
        print(f"   ⚠️  {w}")
    if out.get("backup"):
        _human_run(out["backup"])
    bsu.print_checklist(out["checklist"], print)


def cmd_backup_setup(args):
    if args.status:
        cl = bsu.setup_checklist()
        _h("emit")(args, cl, human=lambda c: (print("🧭 Backup setup " + ("complete" if c["complete"] else
                                                                         f"— next: {c['next_step']}")),
                                               bsu.print_checklist(c, print)))
        return _h("EXIT_OK") if cl["complete"] else _h("EXIT_FAILURE")
    if not args.non_interactive:
        if not sys.stdin.isatty():
            raise _usage("No terminal for the setup wizard; use --non-interactive with --dest-type/--url/--path.")
        out = bsu.run_interactive()
        return _h("EXIT_USAGE") if out.get("cancelled") else _h("EXIT_OK")
    plan = {}
    if args.dest_type:
        target = args.url if args.dest_type == "smb" else args.path
        plan["destinations"] = [{"name": args.name, "kind": args.dest_type, "target": target,
                                 "profile": args.profile}]
    if args.passphrase_stdin:
        plan["passphrase"] = sys.stdin.readline().rstrip("\n")
    if args.photos:
        plan["photos_library"] = args.photos
    if args.no_secrets:
        plan["disable_secrets"] = True
    sch = {k: v for k, v in (("frequency", args.frequency), ("time", args.time), ("weekday", args.weekday),
                             ("catch_up", _on_off(args.catch_up))) if v is not None}
    if args.no_schedule:
        sch["enabled"] = False
    if sch:
        plan["schedule"] = sch
    try:
        if args.dest_type and args.test:
            r = bsu.test_destination(
                bsu.build_destination(plan["destinations"][0]),
                notify=lambda m: print(f"⏳ {m}", file=sys.stderr, flush=True))
            if not r["ok"]:
                raise _h("CLIError")(f"Destination test failed: {r['message']}", _h("EXIT_ENV"))
        out = bsu.run_noninteractive(plan, run=args.run, progress=_progress(args))
    except bsu.SetupError as e:
        raise _usage(str(e))
    except bm.BackupBusy as e:
        raise _h("CLIError")(str(e), _h("EXIT_FAILURE"))
    _h("emit")(args, out, human=_human_setup)
    ok = out["backup"] is None or out["backup"].get("success")
    return _h("EXIT_OK") if ok else _h("EXIT_FAILURE")


# --------------------------------------------------------------------------
# restore
# --------------------------------------------------------------------------
def cmd_restore(args):
    import restore_manager as rm

    cfg = _load()
    try:
        source = rm.resolve_source(cfg, args.source)
    except (bc.ConfigError, bm.BackupError) as e:
        raise _usage(str(e))
    if args.action == "list":
        try:
            out = rm.list_machines(source)
        except bm.BackupError as e:
            raise _h("CLIError")(str(e), _h("EXIT_ENV"))
        _h("emit")(args, out, human=lambda o: [print(f"🖥  {m['machine_id']:<24} {m.get('created_at') or '?'}")
                                               for m in o["machines"]] or print("No backups found."))
        return _h("EXIT_OK")

    cats = _h("split")(args.category) or None
    if args.to and not args.path:
        raise _usage("--to goes with --path")
    if args.path:
        if not cats or len(cats) != 1:
            raise _usage("--path needs exactly one --category, e.g. --category workspaces --path workspaces/app/.env")
        home = bc.home_dir() + os.sep  # the shell expands ~
        paths = [p[len(home):] if p.startswith(home) else p for p in args.path]
        try:
            r = rm.restore_paths(cfg, source, cats[0], paths, machine_id=args.machine, to=args.to,
                                 dry_run=args.dry_run, overwrite=args.overwrite, progress=_progress(args))
        except (bc.ConfigError, rm.RestoreError) as e:
            raise _h("CLIError")(str(e), _h("EXIT_FAILURE"))
        except bm.BackupError as e:
            raise _h("CLIError")(str(e), _h("EXIT_ENV"))
        _h("emit")(args, r, human=rm.print_paths_human)
        return _h("EXIT_OK") if r["success"] else _h("EXIT_FAILURE")

    passphrase, ask_again = None, None
    wants_secrets = (cats is None or "secrets" in cats) and not args.dry_run and not args.no_secrets
    if wants_secrets:
        if args.passphrase_stdin:
            passphrase = sys.stdin.readline().rstrip("\n")
        else:
            passphrase = bm.get_passphrase(cfg["secrets"]["keychain_service"])
            if sys.stdin.isatty():
                def ask_again():
                    return getpass.getpass("Passphrase of this backup (Enter to skip secrets): ") or None
            if not passphrase and sys.stdin.isatty():
                passphrase = getpass.getpass("Secrets bundle passphrase (Enter to skip secrets): ") or None
    try:
        r = rm.restore(
            cfg, source,
            machine_id=args.machine,
            categories=cats,
            dry_run=args.dry_run,
            passphrase=passphrase,
            skip_secrets=args.no_secrets or (wants_secrets and not passphrase),
            install_software=not args.no_install,
            overwrite=args.overwrite,
            progress=_progress(args),
            ask_passphrase=ask_again,
        )
    except (bc.ConfigError, rm.RestoreError) as e:
        raise _h("CLIError")(str(e), _h("EXIT_FAILURE"))
    _h("emit")(args, r, human=rm.print_human)
    if _h("output_mode")(args) == "human" and not _h("is_quiet")(args) and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            rm.offer_scripts(r, lambda q: input(f"{q} [y/N] ").strip().lower().startswith("y"))
        except (KeyboardInterrupt, EOFError):
            print("\nThe scripts are listed above; run them any time.")
    return _h("EXIT_OK") if r["success"] else _h("EXIT_FAILURE")


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------
def register(subparsers, common, helpers):
    H.update(helpers)

    p = subparsers.add_parser("doctor", help="Test whether a restore would work (exit 0 ok, 1 warnings, 2 problems)",
                              parents=[common])
    p.set_defaults(func=cmd_doctor)
    p.add_argument("--quick", action="store_true", help="Skip what needs the backup destinations")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--alerts", action="store_true", help="Turn notifications about backup problems on")
    g.add_argument("--no-alerts", action="store_true", help="Turn them off")

    bp = subparsers.add_parser("backup", help="Targeted backup: configs, secrets (encrypted), inventory & workspaces",
                               parents=[common])
    bp.set_defaults(func=cmd_backup_status)
    bsub = bp.add_subparsers(dest="backup_cmd", metavar="ACTION")

    def add(name, help_text, func):
        p = bsub.add_parser(name, help=help_text, parents=[common])
        p.set_defaults(func=func)
        return p

    add("status", "Show destinations, schedule and last results", cmd_backup_status)

    p = add("setup", "Guided first-time setup (destination, passphrase, schedule, first backup)", cmd_backup_setup)
    p.add_argument("--status", action="store_true", help="Only show the setup checklist (exit 1 if incomplete)")
    p.add_argument("--non-interactive", "-y", action="store_true", help="No prompts; use the flags below")
    p.add_argument("--dest-type", choices=list(bsu.DEST_KINDS), help="Destination to add")
    p.add_argument("--name", help="Destination name (default nas/local/icloud/onedrive)")
    p.add_argument("--url", help="smb://host/share[/path]")
    p.add_argument("--path", help="Folder path (or sub-folder for icloud/onedrive)")
    p.add_argument("--profile", choices=list(bc.VALID_PROFILES))
    p.add_argument("--test", action="store_true", help="Test the destination first; abort if unreachable")
    p.add_argument("--passphrase-stdin", action="store_true", help="Read the secrets passphrase from stdin")
    p.add_argument("--photos", choices=list(bc.PHOTOS_MODES), help="Photos library: include (default) or skip")
    p.add_argument("--no-secrets", action="store_true", help="Turn the secrets category off")
    p.add_argument("--frequency", choices=list(bc.VALID_FREQUENCIES))
    p.add_argument("--time", help="Run time (02:00, 9pm)")
    p.add_argument("--weekday", help="Weekly: 0-6 (0=Sunday) or a day name")
    p.add_argument("--catch-up", choices=["on", "off"])
    p.add_argument("--no-schedule", action="store_true", help="Manual backups only (no LaunchAgent)")
    p.add_argument("--run", choices=list(bsu.RUN_CHOICES), default="none",
                   help="First backup afterwards: none (default), dry or full")

    p = add("run", "Back up now (all enabled destinations by default)", cmd_backup_run)
    p.add_argument("--dest", "-d", action="append", metavar="NAME", help="Destination(s) to use")
    p.add_argument("--category", "-c", action="append", metavar="ID", help=f"Only these: {', '.join(bc.CATEGORY_IDS)}")
    p.add_argument("--dry-run", action="store_true", help="Show what would be copied without writing")
    p.add_argument("--scheduled", action="store_true", help="Scheduled mode: only destinations that are due")

    p = add("verify", "Compare the backup with this Mac and report drift", cmd_backup_verify)
    p.add_argument("--dest", "-d", action="append", metavar="NAME")
    p.add_argument("--checksum", action="store_true", help="Also compare file contents (slow)")

    p = add("list", "List machines/backups stored at destinations", cmd_backup_list)
    p.add_argument("--dest", "-d", action="append", metavar="NAME")

    p = add("audit", "Migration readiness: unpushed repos, manual apps, sizes, warnings", cmd_backup_audit)
    p.add_argument("--no-sizes", action="store_true", help="Skip the (slower) size estimate")

    p = add("config", "Show, initialise or edit ~/.config/bushel/backup.toml", cmd_backup_config)
    p.add_argument("action", nargs="?", default="show", choices=["show", "init", "edit", "path"])
    p.add_argument("--force", action="store_true", help="init: overwrite an existing config with defaults")

    p = add("category", "List or toggle backup categories", cmd_backup_category)
    p.add_argument("action", nargs="?", default="list", choices=["list", "enable", "disable"])
    p.add_argument("ids", nargs="*", help="Category IDs or 'all'")

    p = add("home", "The rest of the home folder: preview sizes, decide about large items", cmd_backup_home)
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "scan", "enable", "disable", "include", "exclude"])
    p.add_argument("items", nargs="*", help="include/exclude: files or folders in your home folder")

    p = add("workspaces", "Workspace roots, .gitignore toggle and per-folder ignore file", cmd_backup_workspaces)
    p.add_argument("--gitignore", choices=["on", "off"], 
                   help="Honor .gitignore inside git repositories (on = Yes, off = No). " + bc.GITIGNORE_HELP)
    p.add_argument("--ignore-file", metavar="NAME", help="Per-folder ignore file name (default .bushelignore)")
    p.add_argument("--add-root", action="append", metavar="PATH")
    p.add_argument("--remove-root", action="append", metavar="PATH")

    p = add("photos", "Include the Photos library in backups, or skip it", cmd_backup_photos)
    p.add_argument("mode", nargs="?", choices=list(bc.PHOTOS_MODES), help="Omit to show the current choice")

    p = add("excludes", "Dependency/build folder excludes (~/.config/bushel/backup-excludes)", cmd_backup_excludes)
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove", "reset", "path"])
    p.add_argument("patterns", nargs="*", help="Gitignore-style patterns, e.g. node_modules/ '*.log'")

    p = add("dest", "Manage destinations (NAS/SMB, folder, iCloud Drive, OneDrive)", cmd_backup_dest)
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove", "test", "enable", "disable", "set"])
    p.add_argument("name", nargs="?")
    p.add_argument("--type", "-t", choices=["smb", "folder", "icloud", "onedrive"], default="folder")
    p.add_argument("--url", help="smb://host/share[/path]")
    p.add_argument("--path", help="Folder path (or sub-folder for icloud/onedrive; default Bushel)")
    p.add_argument("--profile", choices=list(bc.VALID_PROFILES), help="full (default) or essentials")
    p.add_argument("--keep-days", type=int, help="Days to keep replaced/deleted files (default 30, 0 = none)")

    p = add("schedule", "Backup schedule (hourly/daily/weekly) with catch-up", cmd_backup_schedule)
    p.add_argument("action", nargs="?", default="show", choices=["show", "set", "enable", "disable", "install", "log"])
    p.add_argument("--frequency", choices=list(bc.VALID_FREQUENCIES))
    p.add_argument("--time", help="Run time (02:00, 9pm); for hourly only the minute is used")
    p.add_argument("--weekday", help="Weekly: 0-6 (0=Sunday) or a day name")
    p.add_argument("--catch-up", choices=["on", "off"], help="Run missed backups as soon as possible (default on)")
    p.add_argument("--ac-power", choices=["on", "off"], help="Only run scheduled backups on AC power")
    p.add_argument("--priority", choices=list(bc.VALID_PRIORITIES),
                   help="Scheduled runs: auto (normal when first/large, low when routine), normal or low")
    p.add_argument("--lines", type=int, default=40, help="log: lines to show")

    p = add("secrets", "Encrypted secrets bundle: passphrase & file list", cmd_backup_secrets)
    p.add_argument("action", nargs="?", default="status", choices=["status", "set-passphrase", "list"])
    p.add_argument("--stdin", action="store_true", help="set-passphrase: read the passphrase from stdin")

    rp = subparsers.add_parser("restore", help="Restore a Bushel backup onto this Mac", parents=[common])
    rp.set_defaults(func=cmd_restore)
    rp.add_argument("action", nargs="?", default="run", choices=["run", "list"])
    rp.add_argument("--from", dest="source", metavar="SOURCE",
                    help="Destination name from backup.toml, smb://host/share/path, or a folder path")
    rp.add_argument("--machine", "-m", help="Machine ID to restore (default: the only/most recent one)")
    rp.add_argument("--category", "-c", action="append", metavar="ID", help=f"Only these: {', '.join(bc.CATEGORY_IDS)}")
    rp.add_argument("--dry-run", action="store_true", help="Show the restore plan without changing anything")
    rp.add_argument("--path", action="append", metavar="PATH",
                    help="Only this file or folder of the one --category given (relative to home; repeatable)")
    rp.add_argument("--to", metavar="FOLDER", help="With --path: copy into this folder instead of putting it back")
    rp.add_argument("--no-install", action="store_true", help="Don't reinstall software from the inventory")
    rp.add_argument("--no-secrets", action="store_true", help="Skip the encrypted secrets bundle")
    rp.add_argument("--passphrase-stdin", action="store_true", help="Read the secrets passphrase from stdin")
    rp.add_argument("--overwrite", action="store_true",
                    help="Replace differing files without keeping *.bushel-pre-restore copies")
