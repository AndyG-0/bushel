#!/usr/bin/env python3
"""
Bushel doctor: would a restore work?

`status` shows what was recorded; doctor opens the backup and tries it. It is
read-only apart from temporary files (it may mount a network share and
unmounts it again). Shared by the CLI, TUI and GUI.
"""

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import backup_config as bc
import backup_manager as bm
import backup_schedule
import channel_manager
import git_signing
import restore_manager as rm
import user_settings

OK, WARN, FAIL = "ok", "warn", "fail"
EXIT_CODES = {OK: 0, WARN: 1, FAIL: 2}
ICONS = {OK: "✅", WARN: "⚠️ ", FAIL: "❌"}
OVERDUE_HOURS = {"hourly": 6, "daily": 48, "weekly": 9 * 24}
SAMPLE_PER_CATEGORY = 5
SAMPLE_WALK = 400  # files looked at per category when picking the sample
SAMPLE_MAX = 8 << 20
LOW_DISK_WARN, LOW_DISK_FAIL = 0.10, 0.03


class Report:
    def __init__(self, say):
        self.checks, self.say = [], say

    def add(self, cid, title, status, detail, fix="", items=()):
        self.checks.append({"id": cid, "title": title, "status": status, "detail": detail,
                            "fix": fix if status != OK else "", "items": list(items)})

    def guard(self, cid, title, fn, *args):
        """Run one check; a check that breaks is a finding, not a crash."""
        self.say(f"🩺 {title}…")
        try:
            fn(self, *args)
        except Exception as e:
            self.add(cid, title, WARN, f"could not be checked: {e}")


def _age(when, now):
    hours = (now - when).total_seconds() / 3600
    return f"{hours:.0f} h ago" if hours < 48 else f"{hours / 24:.0f} days ago"


def overdue(cfg, dstate, now=None):
    """True when a destination has gone too long without a complete backup."""
    now = now or datetime.now().astimezone()
    last = bm.parse_iso(dstate.get("last_success"))
    if last is None:
        return False  # never finished is its own finding
    return (now - last).total_seconds() > OVERDUE_HOURS.get(cfg["schedule"].get("frequency"), 48) * 3600


# --------------------------------------------------------------------------
# This Mac
# --------------------------------------------------------------------------
def check_version(r):
    channel = scheduled_channel()
    path = channel_manager.get_channel_install_dir(channel)
    title, fix = "Installed version", "bushel channel sync"
    if not backup_schedule.global_launcher():
        return r.add("version", title, WARN, "Bushel is not installed outside this checkout; scheduled backups depend "
                     "on this folder.", "./scripts/bootstrap.sh")
    git = channel_manager.get_current_git_info(path)
    manifest = channel_manager.fetch_channels_manifest(channel_manager.get_channel_settings()["manifest_url"])
    want = manifest.get("channels", {}).get(channel, {}).get("tag")
    have = git["tag"] or git["commit"]
    if git["dirty"]:
        return r.add("version", title, WARN, f"{have} has local changes, so updates are not applied.",
                     f"Review them: git -C {path} status")
    if want and want not in ("unknown", git["tag"], git["branch"], "main") and have != want:
        return r.add("version", title, WARN, f"{have} is installed; {channel} is {want}.", fix)
    r.add("version", title, OK, f"{have} ({channel})")


def check_disk(r):
    u = shutil.disk_usage(bc.home_dir())
    frac = u.free / u.total
    status = FAIL if frac < LOW_DISK_FAIL else WARN if frac < LOW_DISK_WARN else OK
    r.add("disk", "Space on this Mac", status, f"{bm.human_bytes(u.free)} free of {bm.human_bytes(u.total)}",
          "bushel storage, then bushel cleanup --dry-run")


def scheduled_channel():
    try:
        with open(channel_manager.get_active_channel_file(), encoding="utf-8") as f:
            name = f.read().strip()
    except OSError:
        name = ""
    return name or "stable"


def scheduled_settings():
    """(values, file to change, repo folder) of the Bushel that runs the schedule: the installed one when there is one."""
    if backup_schedule.global_launcher() and not channel_manager.is_global_environment():
        base = channel_manager.get_channel_install_dir(scheduled_channel())
        defaults = os.path.join(base, "group_vars", "all.yml")
        own = os.path.join(bc.get_config_dir(), "settings.yml")
        # versions before settings.yml existed only read all.yml
        reads_own = os.path.isfile(os.path.join(base, "cli", "user_settings.py"))
        values = user_settings.load(defaults)
        if reads_own and os.path.isfile(own):
            values.update(user_settings.load(own))
        return values, own if reads_own else defaults, base
    return user_settings.load(), user_settings.settings_path(), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check_prune(r):
    values, path, base = scheduled_settings()
    try:
        with open(os.path.join(base, "roles", "cleanup_containers", "tasks", "main.yml"), encoding="utf-8") as f:
            deletes_volumes = "--volumes" in f.read()
    except OSError:
        deletes_volumes = False
    on = [t for t in ("podman", "docker") if values.get(f"{t}_prune_all")]
    if deletes_volumes and on and values.get("schedule_include_cleanup", True):
        return r.add("prune", "Container data", WARN,
                     f"Cleanup deletes unused {' and '.join(on)} images and volumes; volumes are not in any backup.",
                     f"Update Bushel (bushel channel sync), or set {', '.join(f'{t}_prune_all: false' for t in on)} in {path}")
    r.add("prune", "Container data", OK, "Scheduled cleanup leaves container volumes alone")


def check_schedule(r, cfg):
    title = "Schedule"
    sch = cfg["schedule"]
    if not sch.get("enabled", True):
        return r.add("schedule", title, WARN, "Scheduled backups are off.", "bushel backup schedule enable")
    if not backup_schedule.is_installed() or not backup_schedule.is_loaded():
        return r.add("schedule", title, FAIL, "The backup job is not loaded, so nothing runs by itself.",
                     "bushel backup schedule install")
    r.add("schedule", title, OK, backup_schedule.describe(sch))


def check_runs(r, cfg, state):
    now = datetime.now().astimezone()
    for d in [d for d in cfg["destinations"] if d.get("enabled", True)]:
        s = state["destinations"].get(d["name"], {})
        cid, title = f"runs:{d['name']}", f"Last backup to {d['name']}"
        last = bm.parse_iso(s.get("last_success"))
        msg = s.get("message", "")
        fix = "bushel backup run"
        if "No route to host" in msg:
            fix = (f"{fix}. If the NAS answers from Terminal, macOS may be keeping the scheduled backup off the "
                   "local network: allow it in System Settings → Privacy & Security → Local Network")
        if last is None:
            what = f"Last attempt was {s['status']}: {msg}" if s.get("status") else "It has never run."
            r.add(cid, title, FAIL, f"No complete backup yet. {what}", fix)
        elif overdue(cfg, s, now):
            r.add(cid, title, FAIL, f"Last complete backup {_age(last, now)}. {msg}".strip(), fix)
        elif s.get("status") != "ok":
            r.add(cid, title, WARN, f"Last complete backup {_age(last, now)}, then {s.get('status')}: {msg}",
                  fix)
        else:
            r.add(cid, title, OK, f"Complete, {_age(last, now)}")


def check_undecided(r, cfg, state):
    title = "Home folder"
    if not cfg["categories"].get("home"):
        return r.add("home", title, WARN, "Only listed folders are backed up; anything else in home is not.",
                     "bushel backup home scan, then bushel backup home enable")
    und = bm.undecided_items(cfg, state)
    if und:
        return r.add("home", title, WARN, f"{len(und)} large item(s) are not backed up until you decide",
                     "bushel backup home include|exclude ITEM",
                     [f"{u['path']} ({bm.human_bytes(u['bytes'])})" for u in und])
    r.add("home", title, OK, "Nothing is waiting for a decision")


def check_offsite(r, cfg):
    title = "Copy away from home"
    cloud = os.path.expanduser("~/Library/Mobile Documents"), os.path.expanduser("~/Library/CloudStorage")
    off = [d["name"] for d in cfg["destinations"] if d.get("enabled", True) and d["type"] == "folder"
           and bc.expand_home(d["path"]).startswith(cloud)]
    if off:
        return r.add("offsite", title, OK, ", ".join(off))
    r.add("offsite", title, WARN, "Every copy is on local storage; losing it together with this Mac loses everything.",
          "bushel backup dest add cloud --type icloud")


def check_repos(r, cfg):
    repos, _ = bm.find_git_repos(cfg["workspaces"].get("roots"), cfg)
    with ThreadPoolExecutor(8) as ex:
        bad = [h for h in ex.map(bm.repo_health, repos) if h["issues"]]
    if bad:
        return r.add("repos", "Git repositories", WARN,
                     f"{len(bad)} of {len(repos)} hold work that exists nowhere but here and the backup",
                     "git push, or add a remote", [f"{h['path']}: {', '.join(h['issues'])}" for h in bad])
    r.add("repos", "Git repositories", OK, f"{len(repos)} pushed and clean")


def check_databases(r, cfg):
    if not cfg["categories"].get("home") or cfg["hooks"]["pre_backup"]:
        return
    raw = []
    for item in sorted(os.listdir(bc.home_dir())):
        top = os.path.join(bc.home_dir(), item)
        if item.startswith(".") or item in ("Library", "Applications") or item in cfg["home"]["exclude"] \
                or os.path.islink(top) or not os.path.isdir(top):
            continue
        for dirpath, dirs, files in os.walk(top):
            if "PG_VERSION" in files or "ibdata1" in files:
                raw.append(bm.home_rel(dirpath))
                dirs[:] = []
            elif dirpath[len(top):].count(os.sep) >= 2:
                dirs[:] = []
    if raw:
        r.add("databases", "Database servers", WARN, "Data folders copied while the server runs may not restore.",
              "Add a dump command under [hooks] pre_backup (bushel backup config edit)", raw)


def check_signing(r, online):
    """A GPG key that git doesn't sign with, or GitHub can't verify. Silent without a key."""
    res = git_signing.check(online=online)
    title = "Git commit signing"
    if not res["applies"]:
        return
    if res["problems"]:
        return r.add("signing", title, WARN,
                     f"{len(res['problems'])} step(s) left before GitHub shows commits signed with {res['key']} "
                     "as Verified", "Run the commands shown, then check one commit: git log --show-signature -1. "
                     "Don't want signed commits? git config --global commit.gpgsign false",
                     [f"{p['what']}: " + "; ".join(p["commands"]) for p in res["problems"]])
    r.add("signing", title, OK, f"Commits are signed with {res['key']}"
          + (", and GitHub has the key" if res["github"] == "has" else ""))


# --------------------------------------------------------------------------
# The backup itself
# --------------------------------------------------------------------------
def check_destination(r, cfg, dest):
    """Everything that needs the destination, in one mount."""
    name = dest["name"]
    title = f"Destination {name}"
    try:
        with bm.MountedDestination(dest, create=False) as md:
            u = shutil.disk_usage(md.base)
            low = u.free / u.total < 0.05
            # SMB shares often report access wrongly, so this is only a hint
            writable = os.access(md.base, os.W_OK)
            r.add(f"dest:{name}", title, WARN if low or not writable else OK,
                  f"{bm.human_bytes(u.free)} free of {bm.human_bytes(u.total)}"
                  + ("" if writable else "; looks read-only"), "Free space or check the share's permissions")
            root = bm.machine_root(md.base, bc.resolve_machine_id(cfg))
            try:
                with open(os.path.join(root, "manifest.json"), encoding="utf-8") as f:
                    man = json.load(f)
            except (OSError, ValueError) as e:
                return r.add(f"manifest:{name}", f"Backup record on {name}", FAIL,
                             f"No readable backup of this Mac here ({e})", "bushel backup run")
            check_manifest(r, name, man, root)
            if cfg["categories"].get("secrets"):
                r.guard(f"secrets:{name}", f"Encrypted bundle on {name}", check_secrets, cfg, name, root)
            r.guard(f"restore:{name}", f"Sample restore from {name}", check_sample, name, root)
    except (bm.BackupError, bc.ConfigError, OSError) as e:
        r.add(f"dest:{name}", title, FAIL, str(e), f"bushel backup dest test {name}")


def check_manifest(r, name, man, root):
    unreadable = sorted({p for s in man.get("categories", {}).values() for p in s.get("unreadable", [])})
    if unreadable:
        r.add(f"unreadable:{name}", f"Read by the backup to {name}", FAIL,
              f"{len(unreadable)} location(s) could not be read and are missing or stale in the backup",
              "Give the Python that runs the job Full Disk Access (bushel backup schedule shows the job)",
              [bm.home_rel(p) for p in unreadable])
    failed = man.get("inventory_failed", [])
    if failed:
        r.add(f"inventory:{name}", f"Software list on {name}", WARN, "Some lists are not current",
              "Run the failing commands yourself and fix what they report",
              [f if isinstance(f, str) else json.dumps(f) for f in failed])
    if not os.path.isfile(os.path.join(root, "current", "inventory", "Brewfile")):
        r.add(f"brewfile:{name}", f"Brewfile on {name}", FAIL, "Missing, so software can't be reinstalled from it",
              "bushel backup run --category inventory")


def open_bundle(bundle, passphrase):
    """(files listed, files missing) of a bundle; raises BackupError if it can't be opened."""
    with bm.open_secrets_image(bundle, passphrase) as mp:
        try:
            with open(os.path.join(mp, "secrets-index.json"), encoding="utf-8") as f:
                listed = json.load(f).get("files", [])
        except (OSError, ValueError) as e:
            raise bm.BackupError("it has no readable index") from e
        return listed, [i["path"] for i in listed if not os.path.isfile(os.path.join(mp, "home", i["path"]))]


def check_secrets(r, cfg, name, root):
    cid, title = f"secrets:{name}", f"Encrypted bundle on {name}"
    d = os.path.join(root, "secrets")
    bundles = bm.list_secret_bundles(d)
    if not bundles:
        return r.add(cid, title, FAIL, "There is none: keys and credentials are not backed up.",
                     "bushel backup secrets set-passphrase, then bushel backup run")
    pw = bm.get_passphrase(cfg["secrets"]["keychain_service"])
    if not pw:
        return r.add(cid, title, FAIL, "No passphrase in the Keychain, so it can't be tested or renewed.",
                     "bushel backup secrets set-passphrase")
    try:
        listed, missing = open_bundle(os.path.join(d, bundles[-1]), pw)
    except bm.BackupError as e:
        return r.add(cid, title, FAIL, f"{bundles[-1]}: {e}", "Keep older bundles; make a new one: bushel backup run")
    # Compare with what this Mac has now, so a key added since shows up.
    with tempfile.TemporaryDirectory(prefix="bushel-doctor-") as t:
        plan = bm.build_plan(cfg, ["secrets"] + (["home"] if cfg["categories"].get("home") else []), t)
    have = {i["path"] for i in listed}
    absent = sorted(e.rel for e in plan["categories"]["secrets"]["entries"] if e.rel not in have)
    if missing:
        return r.add(cid, title, FAIL, f"{len(missing)} listed file(s) are missing inside it", "bushel backup run", missing)
    if absent:
        return r.add(cid, title, WARN, f"Opens ({len(listed)} files), but {len(absent)} on this Mac are not in it yet",
                     "bushel backup run", absent)
    r.add(cid, title, OK, f"Opens with the Keychain passphrase; {len(listed)} files")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def records_modes(cat_dir):
    """Older versions didn't record permissions; newer ones always write the key, even with nothing to note."""
    try:
        with open(os.path.join(cat_dir, bm.META_FILE), encoding="utf-8") as f:
            return "modes" in json.load(f)
    except (OSError, ValueError):
        return False


def check_sample(r, name, root):
    """Restore a few files of every category into a temporary folder and compare them."""
    cid, title = f"restore:{name}", f"Sample restore from {name}"
    current = os.path.join(root, "current")
    bad, checked, compared, links, no_modes = [], 0, 0, 0, []
    with tempfile.TemporaryDirectory(prefix="bushel-doctor-") as tmp:
        for cat in sorted(os.listdir(current)):
            cat_dir = os.path.join(current, cat)
            if not os.path.isdir(cat_dir):
                continue
            meta = bm.read_meta(cat_dir)
            pool = []
            for dirpath, dirs, files in os.walk(cat_dir):
                random.shuffle(dirs)
                pool += [os.path.join(dirpath, f) for f in files if f != bm.META_FILE and f not in bm.FINDER_FILES
                         and not f.endswith(bm.PARTIAL_SUFFIX)]
                if len(pool) >= SAMPLE_WALK:
                    break
            if pool and cat != "inventory" and not records_modes(cat_dir):
                no_modes.append(cat)
            pool = [p for p in random.sample(pool, min(len(pool), SAMPLE_PER_CATEGORY * 4))
                    if os.path.getsize(p) <= SAMPLE_MAX][:SAMPLE_PER_CATEGORY]
            for src in pool:
                rel = os.path.relpath(src, cat_dir)
                target = os.path.join(tmp, cat, rel)
                try:
                    mode = rm.mode_for(cat, meta, rel)
                    rm.place_file(src, target, mode, False, False, rm._new_stats())
                    checked += 1
                    if _sha(src) != _sha(target) or os.stat(target).st_mode & 0o777 != mode:
                        bad.append(f"{cat}/{rel}: the restored copy differs")
                    live = rm.target_for(rel)
                    # An untouched original must have the same contents; an edited one says nothing.
                    if cat != "inventory" and os.path.isfile(live) and not bm.is_sqlite(live):
                        a, b = os.stat(live), os.stat(src)
                        if a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) <= bm.MTIME_TOLERANCE:
                            compared += 1
                            if _sha(live) != _sha(target):
                                bad.append(f"{cat}/{rel}: differs from the unchanged original")
                except (OSError, ValueError) as e:
                    bad.append(f"{cat}/{rel}: {e}")
            for rel, to in list(meta["symlinks"].items())[:SAMPLE_PER_CATEGORY]:
                target = os.path.join(tmp, cat + ".links", rel)
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    os.symlink(to, target)
                    links += 1
                except OSError as e:
                    bad.append(f"{cat}/{rel}: {e}")
    detail = f"{checked} files and {links} links restored, {compared} compared with their unchanged originals"
    if bad:
        return r.add(cid, title, FAIL, f"{len(bad)} problem(s); {detail}", "bushel backup verify --checksum", bad)
    if not checked:
        return r.add(cid, title, FAIL, "There was nothing to restore", "bushel backup run")
    if no_modes:
        return r.add(cid, title, WARN, f"{detail}, but file permissions are not recorded for: {', '.join(no_modes)}",
                     "Update Bushel, then bushel backup run")
    r.add(cid, title, OK, detail)


# --------------------------------------------------------------------------
def run(cfg=None, destinations=True, progress=None):
    """All checks. ``destinations=False`` skips what needs the destinations (fast, offline)."""
    r = Report(progress or (lambda m: None))
    try:
        cfg = cfg or bc.load_config(create=False)
    except bc.ConfigError as e:
        r.add("config", "Configuration", FAIL, str(e), "bushel backup config edit")
        cfg = None
    if cfg is not None:
        state, _ = bm.display_state()
        if not cfg["destinations"]:
            r.add("config", "Configuration", FAIL, "No backup destination", "bushel backup setup")
        r.guard("schedule", "Schedule", check_schedule, cfg)
        r.guard("runs", "Last backups", check_runs, cfg, state)
        if destinations:
            for d in cfg["destinations"]:
                if d.get("enabled", True):
                    r.guard(f"dest:{d['name']}", f"Destination {d['name']}", check_destination, cfg, d)
        r.guard("home", "Home folder", check_undecided, cfg, state)
        r.guard("databases", "Database servers", check_databases, cfg)
        r.guard("offsite", "Copy away from home", check_offsite, cfg)
        r.guard("repos", "Git repositories", check_repos, cfg)
    r.guard("signing", "Git commit signing", check_signing, destinations)
    r.guard("prune", "Container data", check_prune)
    r.guard("disk", "Space on this Mac", check_disk)
    r.guard("version", "Installed version", check_version)
    counts = {s: sum(c["status"] == s for c in r.checks) for s in (OK, WARN, FAIL)}
    worst = FAIL if counts[FAIL] else WARN if counts[WARN] else OK
    res = {"status": worst, "exit_code": EXIT_CODES[worst], "counts": counts, "checks": r.checks,
           "checked_at": bm.now_iso(), "summary": summary(counts)}
    if destinations:
        _remember(res)
    return res


def _result_path():
    return os.path.join(bm.state_dir(), "doctor.json")


def _remember(res):
    """Kept so the TUI and GUI can show the last result without running everything again."""
    try:
        os.makedirs(bm.state_dir(), exist_ok=True)
        with open(_result_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(res, f)
        os.replace(_result_path() + ".tmp", _result_path())
    except OSError:
        pass


def last_result():
    """The last full run, or None."""
    try:
        with open(_result_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and {"status", "summary", "checks", "checked_at"} <= set(data) else None
    except (OSError, ValueError):
        return None


def summary(counts):
    if counts[FAIL]:
        return f"Not ready to restore: {counts[FAIL]} problem(s), {counts[WARN]} warning(s)"
    if counts[WARN]:
        return f"Restorable, with {counts[WARN]} warning(s)"
    return "Ready to restore"


def print_human(res, limit=8):
    print("=" * 78)
    print(f"🩺 Bushel Doctor: {res['summary']}")
    print("=" * 78)
    for c in sorted(res["checks"], key=lambda c: (FAIL, WARN, OK).index(c["status"])):
        print(f"{ICONS[c['status']]} {c['title']}: {c['detail']}")
        for i in c["items"][:limit]:
            print(f"     • {i}")
        if len(c["items"]) > limit:
            print(f"     … and {len(c['items']) - limit} more (--json lists all)")
        if c["fix"]:
            print(f"     → {c['fix']}")
    print("=" * 78)


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------
def notify(text, title="Bushel backup"):
    script = "on run a\ndisplay notification (item 1 of a) with title (item 2 of a)\nend run"
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script, re.sub(r"\s+", " ", text)[:200], title],
                       capture_output=True, timeout=15)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def alerts(cfg, state, now=None, send=notify):
    """Notify about a failed, partial or overdue scheduled backup, at most once a day per issue.

    Updates state["alerts"]; the caller saves it. Returns what was sent.
    """
    if not cfg.get("alerts", {}).get("enabled", True):
        return []
    now = now or datetime.now().astimezone()
    sent, before = {}, state.get("alerts", {})
    out = []
    for d in cfg["destinations"]:
        if not d.get("enabled", True):
            continue
        s = state["destinations"].get(d["name"], {})
        issues = []
        if s.get("status") in ("failed", "partial"):
            issues.append((s["status"], f"{d['name']}: {s['status']}. {s.get('message', '')}"))
        if overdue(cfg, s, now):
            issues.append(("overdue", f"{d['name']}: no complete backup since {s['last_success'][:10]}"))
        for kind, text in issues:
            key = f"{d['name']}:{kind}"
            last = bm.parse_iso(before.get(key))
            if last and (now - last).total_seconds() < 86400:
                sent[key] = before[key]
            elif send(text):
                sent[key] = now.isoformat(timespec="seconds")
                out.append(text)
    state["alerts"] = sent  # a problem that went away alerts again when it returns
    return out
