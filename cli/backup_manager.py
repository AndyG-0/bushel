#!/usr/bin/env python3
"""
Bushel backup engine shared by the CLI, TUI and GUI (stdlib only).

Design
------
* **Targeted:** software is *inventoried* (Brewfile, App Store, VS Code, global
  tools, manually installed apps), never copied. Only configs, secrets and real
  work are backed up.
* **Streams straight to the destination** (no local staging of bulk data):
  a mounted SMB share, an external drive, or a cloud-synced folder.
* **Mirror + history:** ``<dest>/<machine_id>/current/<category>/<home-relative path>``
  is an exact mirror. Files that are replaced or deleted are moved to
  ``changed/<stamp>/<category>/...`` and pruned after ``keep_changed_days``.
* **Smart workspaces:** dependency folders from ``~/.config/bushel/backup-excludes``,
  per-folder ``.bushelignore`` files and (optionally) git's own ignore rules
  prune the walk. Secret-looking files (``.env`` …) never land in the plain
  copy; they go to the encrypted secrets bundle instead.
* **Secrets:** AES-256 encrypted disk image (``hdiutil``), passphrase in the login
  Keychain so scheduled runs work unattended.
"""

import errno
import ctypes
import fcntl
import glob
import hashlib
import json
import os
import plistlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime, timedelta

import backup_config as bc
from ignore_rules import RuleSet, is_ignored, matches_any
from state_manager import get_default_state_dir

FORMAT_VERSION = 1
META_FILE = ".bushel-meta.json"
SETTINGS_DIR = "bushel-settings"  # inside the inventory: Bushel's own backup.toml & backup-excludes
PARTIAL_SUFFIX = ".bushel-partial"
STAMP_FMT = "%Y%m%d-%H%M%S"
MTIME_TOLERANCE = 2.0
INVENTORY_TIMEOUT = 180
SECRETS_VOLNAME = "Bushel Secrets"


class BackupError(RuntimeError):
    """A backup operation failed (exit code 1)."""


class DestinationUnavailable(BackupError):
    """The destination could not be reached/mounted (counts as a missed run)."""


class BackupBusy(BackupError):
    """Another backup run holds the lock."""


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------
def state_dir():
    return get_default_state_dir()


def state_path():
    return os.path.join(state_dir(), "backup.json")


def load_state():
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("destinations", {})
            return data
    except (OSError, ValueError):
        pass
    return {"destinations": {}, "last_run": None}


def save_state(data):
    os.makedirs(state_dir(), exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, state_path())


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        return dt if dt.tzinfo else dt.astimezone()
    except ValueError:
        return None


class RunLock:
    """Non-blocking exclusive lock so scheduled and manual runs never overlap."""

    def __init__(self, path=None):
        self.path = path or os.path.join(state_dir(), "backup.lock")
        self.fd = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.fd)
            self.fd = None
            raise BackupBusy("Another backup is already running.")
        os.ftruncate(self.fd, 0)
        os.write(self.fd, str(os.getpid()).encode())
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def is_running():
    try:
        with RunLock():
            return False
    except BackupBusy:
        return True


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _run(cmd, timeout=60, input_text=None, input_bytes=None):
    """Run a command; never raises for missing tools or timeouts."""
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=input_bytes is None,
            input=input_bytes if input_bytes is not None else input_text,
            timeout=timeout,
        )
        return res.returncode, res.stdout, res.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"


def home_rel(path):
    """Destination-relative location for an absolute source path."""
    home = bc.home_dir()
    ap = os.path.abspath(path)
    if ap == home:
        return ""
    if ap.startswith(home + os.sep):
        return os.path.relpath(ap, home)
    return os.path.join("_root", ap.lstrip(os.sep))


def human_bytes(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def icloud_synced_folders():
    """Home folders already synced by iCloud Desktop & Documents."""
    rc, out, _ = _run(["defaults", "read", "com.apple.finder", "FXICloudDriveDesktop"], timeout=5)
    synced = []
    if rc == 0 and out.strip() == "1":
        synced.append("Desktop")
        rc2, out2, _ = _run(["defaults", "read", "com.apple.finder", "FXICloudDriveDocuments"], timeout=5)
        if rc2 != 0 or out2.strip() != "0":
            synced.append("Documents")
    return synced


# --------------------------------------------------------------------------
# File selection
# --------------------------------------------------------------------------
class Entry:
    __slots__ = ("src", "rel", "size", "mtime", "mode", "link")

    def __init__(self, src, rel, size, mtime, mode, link=None):
        self.src, self.rel, self.size, self.mtime, self.mode, self.link = src, rel, size, mtime, mode, link

    def to_dict(self):
        return {"src": self.src, "rel": self.rel, "size": self.size}


def _entry_for(path, st, rel):
    if stat.S_ISLNK(st.st_mode):
        try:
            return Entry(path, rel, 0, st.st_mtime, st.st_mode, link=os.readlink(path))
        except OSError:
            return None
    if stat.S_ISREG(st.st_mode):
        return Entry(path, rel, st.st_size, st.st_mtime, st.st_mode)
    return None  # sockets, fifos, devices


def git_ignored_paths(repo_dir):
    """Paths (relative to repo_dir; dirs end with '/') that git ignores. None on failure."""
    rc, out, _ = _run(
        ["git", "-C", repo_dir, "ls-files", "-z", "--others", "--ignored", "--exclude-standard",
         "--directory", "--no-empty-directory"],
        timeout=180,
    )
    if rc != 0:
        return None
    return set(p for p in out.split("\0") if p)


class Walker:
    """Walks backup sources applying every exclusion layer.

    Layers, lowest to highest precedence for plain files:
      1. ``paths.exclude`` (home-relative, gitignore syntax)
      2. dependency excludes (relative to the walked item; unanchored = any depth)
      3. ``.bushelignore`` in the walked folder and every subfolder
      4. git ignore rules inside repositories found at/under the item (optional)
    Secret-looking files skip layer 4 and are routed to the secrets bundle, so folders
    that only layer 4 excludes are still searched, for secret files and nothing else.
    """

    def __init__(self, cfg, use_dependency_excludes=True, use_gitignore=True, route_secrets=True,
                 skip_abs=(), excludes_path=None):
        self.home = bc.home_dir()
        self.home_rules = RuleSet.from_lines(cfg["paths"].get("exclude", []))
        self.dep_lines = bc.read_excludes(excludes_path) if use_dependency_excludes else []
        self.ignore_name = cfg["workspaces"].get("ignore_file") or ".bushelignore"
        self.use_gitignore = use_gitignore and bool(cfg["workspaces"].get("respect_gitignore", True))
        self.route_secrets = route_secrets
        sec = cfg["secrets"]
        self.secret_patterns = list(sec.get("file_patterns", []))
        self.secret_allow = list(sec.get("allow_patterns", []))
        self.skip_abs = set(os.path.realpath(p) for p in skip_abs if p)
        self.secrets = {}  # abs path -> Entry (home-relative rel)
        self.skipped_bytes = 0
        self.skip_photos = False
        self.kept = []      # Photos libraries left out by choice
        self.problems = []  # locations that exist but could not be read

    def is_secret_name(self, name):
        return matches_any(name, self.secret_patterns) and not matches_any(name, self.secret_allow)

    def _home_excluded(self, path, is_dir):
        rel = os.path.relpath(path, self.home) if path.startswith(self.home + os.sep) else None
        return bool(rel) and is_ignored([self.home_rules], rel, is_dir)

    def _add_secret(self, path, st):
        e = _entry_for(path, st, home_rel(path))
        if e and not e.link:
            self.secrets[path] = e

    def _skip_library(self, path, rel):
        if not self.skip_photos or not path.endswith(bc.PHOTOS_SUFFIX) or os.path.islink(path):
            return False
        if rel not in self.kept:
            self.kept.append(rel)
        return True

    def walk(self, item_abs, dest_prefix=None):
        """Yield Entries for item_abs (a file or folder). rel = dest_prefix/<relative path>."""
        prefix = home_rel(item_abs) if dest_prefix is None else dest_prefix

        secrets_only = set()  # git-ignored folders, walked just for secret files

        def problem(path, err):
            if path in secrets_only or os.path.dirname(path) in secrets_only:
                return  # git-ignored: an unreadable folder here doesn't make the backup incomplete
            rel = os.path.relpath(path, item_abs)
            note_problem(self.problems, path, prefix if rel == "." else os.path.join(prefix, rel), err)

        if self._skip_library(item_abs, prefix):
            return
        try:
            st = os.lstat(item_abs)
        except OSError as err:
            problem(item_abs, err)
            return
        if not stat.S_ISDIR(st.st_mode):
            if self._home_excluded(item_abs, False):
                return
            if self.route_secrets and self.is_secret_name(os.path.basename(item_abs)):
                self._add_secret(item_abs, st)
                return
            e = _entry_for(item_abs, st, prefix)
            if e:
                yield e
            return
        if os.path.realpath(item_abs) in self.skip_abs or self._home_excluded(item_abs, True):
            return

        base_rules = [RuleSet.from_lines(self.dep_lines)] if self.dep_lines else []
        dir_rules = {item_abs: base_rules}
        repos = {}  # repo root abs -> ignored set (or None)

        for dirpath, dirnames, filenames in os.walk(
                item_abs, topdown=True, followlinks=False,
                onerror=lambda err: problem(err.filename or item_abs, err)):
            rules = list(dir_rules.pop(dirpath, base_rules))
            only_secrets = dirpath in secrets_only
            if only_secrets and "pyvenv.cfg" in filenames:
                dirnames[:] = []  # a virtualenv under another name: its CA bundles look like secrets
                continue
            rel_dir = os.path.relpath(dirpath, item_abs)
            rel_dir = "" if rel_dir == "." else rel_dir
            if self.ignore_name in filenames:
                rules.append(RuleSet.from_file(os.path.join(dirpath, self.ignore_name), base=rel_dir))
            if self.use_gitignore and not only_secrets and (".git" in dirnames or ".git" in filenames):
                repos[dirpath] = git_ignored_paths(dirpath)

            def git_ignored(abs_path, is_dir):
                if not repos:
                    return False
                d = abs_path
                while True:
                    d = os.path.dirname(d)
                    if d in repos:
                        ign = repos[d]
                        if not ign:
                            return False
                        r = os.path.relpath(abs_path, d)
                        return (r + "/") in ign if is_dir else r in ign
                    if len(d) <= len(item_abs):
                        return False

            keep = []
            for dn in dirnames:
                ap = os.path.join(dirpath, dn)
                rel = os.path.join(rel_dir, dn) if rel_dir else dn
                if self._skip_library(ap, os.path.join(prefix, rel)):
                    continue
                try:
                    dst = os.lstat(ap)
                except OSError as err:
                    problem(ap, err)
                    continue
                if only_secrets and (dn == ".git" or stat.S_ISLNK(dst.st_mode)):
                    continue
                if stat.S_ISLNK(dst.st_mode):
                    # symlinked dir: record the link itself, never follow
                    if not (is_ignored(rules, rel, True) or self._home_excluded(ap, True)):
                        e = _entry_for(ap, dst, os.path.join(prefix, rel))
                        if e:
                            yield e
                    continue
                if (is_ignored(rules, rel, True) or self._home_excluded(ap, True)
                        or os.path.realpath(ap) in self.skip_abs):
                    continue
                if only_secrets or git_ignored(ap, True):
                    if not self.route_secrets:
                        continue
                    secrets_only.add(ap)
                keep.append(dn)
                dir_rules[ap] = rules
            dirnames[:] = keep

            for fn in filenames:
                ap = os.path.join(dirpath, fn)
                rel = os.path.join(rel_dir, fn) if rel_dir else fn
                if fn.endswith(PARTIAL_SUFFIX) or is_ignored(rules, rel, False) or self._home_excluded(ap, False):
                    continue
                try:
                    fst = os.lstat(ap)
                except OSError as err:
                    problem(ap, err)
                    continue
                if self.route_secrets and stat.S_ISREG(fst.st_mode) and self.is_secret_name(fn):
                    self._add_secret(ap, fst)
                    continue
                if only_secrets or git_ignored(ap, False):
                    continue
                e = _entry_for(ap, fst, os.path.join(prefix, rel))
                if e:
                    yield e


def note_problem(problems, path, rel, err):
    """Record a location that exists but can't be read. Files that are simply gone are not problems."""
    if err.errno in (errno.ENOENT, errno.ENOTDIR) or any(p["rel"] == rel for p in problems):
        return
    problems.append({"path": path, "rel": rel, "error": err.strerror or str(err)})


def _unreadable_for_item(p, problems):
    """Note folders that glob/lexists would silently treat as empty or missing."""
    if not any(c in p for c in "*?["):
        try:
            os.lstat(p)
        except OSError as err:
            note_problem(problems, p, home_rel(p), err)
        return
    parts = p.split(os.sep)
    first = next(i for i, part in enumerate(parts) if any(c in part for c in "*?["))
    for i in range(first, len(parts)):
        for d in glob.glob(os.sep.join(parts[:i]) or os.sep):
            try:
                if stat.S_ISDIR(os.stat(d).st_mode):
                    os.scandir(d).close()
            except OSError as err:
                note_problem(problems, d, home_rel(d), err)


def expand_items(items, problems=None):
    """Expand home-relative path globs to existing absolute paths (sorted, de-duplicated)."""
    out = []
    for it in items or []:
        p = bc.expand_home(it)
        if problems is not None:
            _unreadable_for_item(p, problems)
        matches = glob.glob(p) if any(c in p for c in "*?[") else ([p] if os.path.lexists(p) else [])
        for m in sorted(matches):
            if m not in out:
                out.append(m)
    return out


# --------------------------------------------------------------------------
# Inventory (reinstall, don't copy)
# --------------------------------------------------------------------------
INVENTORY_COMMANDS = [
    ("brew-leaves.txt", ["brew", "leaves", "--installed-on-request"]),
    ("brew-casks.txt", ["brew", "list", "--cask", "-1"]),
    ("brew-taps.txt", ["brew", "tap"]),
    ("mas.txt", ["mas", "list"]),
    ("vscode-extensions.txt", ["code", "--list-extensions", "--show-versions"]),
    ("vscode-insiders-extensions.txt", ["code-insiders", "--list-extensions", "--show-versions"]),
    ("pipx.txt", ["pipx", "list", "--short"]),
    ("uv-tools.txt", ["uv", "tool", "list"]),
    ("npm-global.json", ["npm", "ls", "-g", "--depth=0", "--json"]),
    ("rustup-toolchains.txt", ["rustup", "toolchain", "list"]),
    ("cargo-installs.txt", ["cargo", "install", "--list"]),
    ("go-version.txt", ["go", "version"]),
    ("crontab.txt", ["crontab", "-l"]),
    ("macos-version.txt", ["sw_vers"]),
]


def _app_info(app_path):
    info = {"name": os.path.basename(app_path)[:-4], "path": app_path}
    try:
        with open(os.path.join(app_path, "Contents", "Info.plist"), "rb") as f:
            pl = plistlib.load(f)
        info["bundle_id"] = pl.get("CFBundleIdentifier", "")
        info["version"] = str(pl.get("CFBundleShortVersionString") or pl.get("CFBundleVersion") or "")
    except Exception:
        info["bundle_id"], info["version"] = "", ""
    return info


def cask_app_names():
    rc, out, _ = _run(["brew", "info", "--cask", "--installed", "--json=v2"], timeout=INVENTORY_TIMEOUT)
    names = {}
    if rc != 0:
        return names
    try:
        data = json.loads(out)
    except ValueError:
        return names
    for cask in data.get("casks", []):
        for art in cask.get("artifacts", []):
            if isinstance(art, dict) and "app" in art:
                for a in art["app"]:
                    if isinstance(a, str):
                        names[os.path.basename(a)] = cask.get("token")
                    elif isinstance(a, dict) and a.get("target"):
                        names[os.path.basename(a["target"])] = cask.get("token")
    return names


def application_report(app_dirs=("/Applications", "~/Applications")):
    """Classify installed apps: homebrew cask, App Store, Apple, or manual (needs manual reinstall)."""
    casks = cask_app_names()
    apps = []
    for d in app_dirs:
        d = os.path.expanduser(d)
        for app in sorted(glob.glob(os.path.join(d, "*.app"))):
            info = _app_info(app)
            base = os.path.basename(app)
            if base in casks:
                info["source"], info["cask"] = "homebrew", casks[base]
            elif os.path.exists(os.path.join(app, "Contents", "_MASReceipt", "receipt")):
                info["source"] = "app_store"
            elif info.get("bundle_id", "").startswith("com.apple."):
                info["source"] = "apple"
            else:
                info["source"] = "manual"
            apps.append(info)
    return {
        "apps": apps,
        "manual": [a for a in apps if a["source"] == "manual"],
        "counts": {s: sum(1 for a in apps if a["source"] == s) for s in ("homebrew", "app_store", "apple", "manual")},
    }


def generate_inventory(out_dir):
    """Write the software inventory into out_dir. Returns a summary dict."""
    os.makedirs(out_dir, exist_ok=True)
    produced, missing = [], []
    if shutil.which("brew"):
        rc, _, errtxt = _run(["brew", "bundle", "dump", "--force", "--file", os.path.join(out_dir, "Brewfile")],
                             timeout=INVENTORY_TIMEOUT)
        (produced if rc == 0 else missing).append("Brewfile")
    for fname, cmd in INVENTORY_COMMANDS:
        if not shutil.which(cmd[0]):
            continue
        rc, out, _ = _run(cmd, timeout=INVENTORY_TIMEOUT)
        if rc == 0 and out.strip():
            with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
                f.write(out)
            produced.append(fname)
    report = application_report()
    with open(os.path.join(out_dir, "applications.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    produced.append("applications.json")
    la_src = os.path.expanduser("~/Library/LaunchAgents")
    la_dst = os.path.join(out_dir, "LaunchAgents")
    for p in sorted(glob.glob(os.path.join(la_src, "*.plist"))):
        if os.path.basename(p).startswith("io.bushel."):
            continue  # recreated by `bushel schedule` / `bushel backup schedule`
        os.makedirs(la_dst, exist_ok=True)
        shutil.copy2(p, la_dst)
    if os.path.isdir(la_dst):
        produced.append("LaunchAgents/")
    if copy_bushel_settings(os.path.join(out_dir, SETTINGS_DIR)):
        produced.append(SETTINGS_DIR + "/")
    return {"files": produced, "failed": missing, "manual_apps": [a["name"] for a in report["manual"]]}


def copy_bushel_settings(out_dir):
    """Save Bushel's own backup settings. A password typed into an smb:// URL is never copied."""
    done = []
    for path in (bc.get_config_path(), bc.get_excludes_path()):
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        os.makedirs(out_dir, exist_ok=True)
        text = re.sub(r"(smb://[^:@/\s\"']*):[^/\s\"']*@", r"\1@", text)
        with open(os.path.join(out_dir, os.path.basename(path)), "w", encoding="utf-8") as f:
            f.write(text)
        done.append(os.path.basename(path))
    return done


def _plist_has_keys(path):
    import plistlib
    try:
        with open(path, "rb") as f:
            return bool(plistlib.load(f))
    except Exception:
        return False


def export_preferences(domains, out_dir):
    done = []
    for dom in domains or []:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", dom):
            continue
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, f"{dom}.plist")
        rc, _, _ = _run(["defaults", "export", dom, out], timeout=30)
        if rc == 0 and _plist_has_keys(out):
            done.append(dom)
        elif os.path.exists(out):
            os.remove(out)  # domain absent/empty: never back up (or later import) an empty dict
    return done


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------
PLAIN_ORDER = ("inventory", "dotfiles", "app_configs", "shell_history", "user_data", "workspaces")


def photos_notes(entries, walker):
    """Say plainly what is, and isn't, protected for each Photos library."""
    notes = [f"Photos library skipped by choice: {rel}. It is only safe if it is fully in iCloud Photos or copied "
             "elsewhere. Copies already at the destination are kept but not updated." for rel in walker.kept]
    libs = {}
    for e in entries:
        head, sep, tail = e.rel.partition(bc.PHOTOS_SUFFIX + os.sep)
        if sep:
            t = libs.setdefault(head + bc.PHOTOS_SUFFIX, [0, 0])
            if tail.split(os.sep)[0] in ("originals", "Masters"):
                t[0] += 1
                t[1] += e.size
    for rel, (n, size) in libs.items():
        notes.append(f"{rel}: {n} original file(s), {human_bytes(size)}, are on this Mac. With iCloud Photos' "
                     "Optimize Mac Storage, other originals are only in iCloud and are not in this backup. "
                     "Quit Photos during a backup so the copy is consistent.")
    return notes


def build_plan(cfg, categories, staging_dir, skip_abs=(), progress=None, excludes_path=None):
    """Select files for each requested category.

    Returns {"categories": {cat: {"entries": [...], "files": n, "bytes": n, "notes": [...]}},
             "secrets": {...}}. Inventory files are generated into staging_dir.
    """
    say = progress or (lambda m: None)
    want = set(categories)
    plan = {"categories": {}, "notes": []}
    walker = Walker(cfg, skip_abs=skip_abs, excludes_path=excludes_path)
    plain_walker = Walker(cfg, use_dependency_excludes=False, use_gitignore=False, skip_abs=skip_abs,
                          excludes_path=excludes_path)
    paths = cfg["paths"]
    plain_walker.skip_photos = paths.get("photos_library", "include") == "skip"

    def finish(cat, entries, notes=None, problems=(), keep=()):
        problems = list(problems)
        notes = list(notes or []) + [f"could not read {home_rel(p['path'])} ({p['error']})" for p in problems[:20]]
        if problems:
            say(f"⚠️  {bc.CATEGORY_LABELS.get(cat, cat)}: {len(problems)} location(s) could not be read")
        plan["categories"][cat] = {
            "unreadable": problems,
            "keep": list(keep),
            "entries": entries,
            "files": len(entries),
            "bytes": sum(e.size for e in entries),
            "notes": notes,
        }

    if "inventory" in want:
        say("📦 Collecting software inventory…")
        inv_dir = os.path.join(staging_dir, "inventory")
        summary = generate_inventory(inv_dir)
        entries = list(Walker(cfg, use_dependency_excludes=False, use_gitignore=False,
                              route_secrets=False).walk(inv_dir, dest_prefix=""))
        notes = [f"{len(summary['manual_apps'])} manually installed app(s) need reinstalling by hand"] \
            if summary["manual_apps"] else []
        finish("inventory", entries, notes)
        plan["inventory"] = summary

    if "dotfiles" in want:
        say("🐚 Selecting dotfiles…")
        entries, start = [], len(walker.problems)
        for item in expand_items(paths.get("dotfiles"), walker.problems):
            entries.extend(walker.walk(item))
        finish("dotfiles", entries, problems=walker.problems[start:])

    if "app_configs" in want:
        say("⚙️  Selecting application settings…")
        entries, start = [], len(walker.problems)
        for item in expand_items(paths.get("app_configs"), walker.problems):
            entries.extend(walker.walk(item))
        pref_dir = os.path.join(staging_dir, "preferences")
        exported = export_preferences(paths.get("preferences_domains"), pref_dir)
        if exported:
            entries.extend(Walker(cfg, use_dependency_excludes=False, use_gitignore=False,
                                  route_secrets=False).walk(pref_dir, dest_prefix="_preferences"))
        finish("app_configs", entries, [f"exported preferences: {', '.join(exported)}"] if exported else [],
               problems=walker.problems[start:])

    if "shell_history" in want:
        entries, start = [], len(plain_walker.problems)
        for item in expand_items(paths.get("shell_history"), plain_walker.problems):
            entries.extend(plain_walker.walk(item))
        finish("shell_history", entries, problems=plain_walker.problems[start:])

    if "user_data" in want:
        say("🖼  Selecting personal folders…")
        notes, entries, start = [], [], len(plain_walker.problems)
        skip = icloud_synced_folders() if paths.get("skip_icloud_synced", True) else []
        for item in expand_items(paths.get("user_data"), plain_walker.problems):
            if home_rel(item) in skip:
                notes.append(f"{home_rel(item)} skipped: already synced by iCloud Desktop & Documents")
                continue
            entries.extend(plain_walker.walk(item))
        notes.extend(photos_notes(entries, plain_walker))
        finish("user_data", entries, notes, keep=plain_walker.kept, problems=plain_walker.problems[start:])

    # Workspaces are walked whenever secrets are wanted too, so .env files are always captured.
    if "workspaces" in want or "secrets" in want:
        say("💻 Scanning workspaces (smart excludes)…")
        entries, start = [], len(walker.problems)
        for root in expand_items(cfg["workspaces"].get("roots"), walker.problems):
            entries.extend(walker.walk(root))
        ws_problems = walker.problems[start:]
        if "workspaces" in want:
            finish("workspaces", entries, problems=ws_problems)

    if "secrets" in want:
        say("🔐 Collecting secrets…")
        sec_walker = Walker(cfg, use_dependency_excludes=False, use_gitignore=False, route_secrets=False,
                            skip_abs=skip_abs)
        sec = {}
        for item in expand_items(cfg["secrets"].get("paths"), sec_walker.problems):
            for e in sec_walker.walk(item):
                if not e.link:
                    sec[e.src] = e
        for w in (walker, plain_walker):
            sec.update(w.secrets)
        entries = sorted(sec.values(), key=lambda e: e.rel)
        finish("secrets", entries, problems=sec_walker.problems + ws_problems)

    return plan


# --------------------------------------------------------------------------
# Destinations
# --------------------------------------------------------------------------
def parse_smb_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "smb" or not u.hostname:
        raise bc.ConfigError(f"Invalid SMB URL: {url}")
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if not parts:
        raise bc.ConfigError(f"SMB URL needs a share name: {url}")
    return {
        "user": urllib.parse.unquote(u.username) if u.username else None,
        "host": u.hostname,
        "port": u.port or 445,
        "share": parts[0],
        "subpath": "/".join(parts[1:]),
    }


def smb_mounts():
    """[(host, share, mountpoint)] for mounted SMB volumes."""
    rc, out, _ = _run(["mount"], timeout=10)
    mounts = []
    for ln in out.splitlines():
        m = re.match(r"^//(?:[^@/]*@)?([^/]+)/(.+?) on (.+?) \((smbfs|cifs)", ln)
        if m:
            mounts.append((m.group(1).lower(), urllib.parse.unquote(m.group(2)).lower(), m.group(3)))
    return mounts


def find_smb_mount(info):
    host = info["host"].lower()
    def short(name):
        # "nas" and "nas.example" are the same machine; IP addresses only match exactly
        return name if re.fullmatch(r"[0-9.]+", name) or ":" in name else name.split(".")[0]

    for h, share, mp in smb_mounts():
        if share == info["share"].lower() and short(h) == short(host):
            return mp
    return None


def host_reachable(host, port=445, timeout=3.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


SMB_MOUNT_TIMEOUT = 90           # unattended
SMB_MOUNT_TIMEOUT_PROMPT = 180   # someone is there to fill in the sign-in window


def mount_smb(info, timeout=SMB_MOUNT_TIMEOUT):
    user = f"{urllib.parse.quote(info['user'])}@" if info.get("user") else ""
    share_url = f"smb://{user}{info['host']}/{urllib.parse.quote(info['share'])}"
    script = f'mount volume "{share_url}"'
    rc, _, errtxt = _run(["osascript", "-e", script], timeout=timeout)
    if rc == 124:
        raise DestinationUnavailable(
            f"Gave up after {timeout}s waiting for macOS to connect to {info['host']}/{info['share']}. "
            "Either a sign-in window is open behind other windows, or the macOS sign-in agent is stuck "
            "(reset it with: killall NetAuthSysAgent). You can also mount the share yourself with mount_smbfs; "
            "Bushel uses a share that is already mounted.")
    if rc != 0:
        raise DestinationUnavailable(f"Could not mount {info['host']}/{info['share']}: {errtxt.strip() or rc}")
    mp = find_smb_mount(info)
    if not mp:
        raise DestinationUnavailable(f"Mounted {info['host']}/{info['share']} but could not find its mount point")
    return mp


class MountedDestination:
    """Context manager resolving a destination to a writable base folder.

    For SMB shares that were not already mounted, the share is mounted on
    entry and unmounted on exit.
    """

    def __init__(self, dest, create=True, mount=True, notify=None):
        self.dest, self.create, self.mount, self.notify = dest, create, mount, notify
        self.base = None
        self._mounted_here = None

    def __enter__(self):
        d = self.dest
        if d["type"] == "folder":
            base = bc.expand_home(d["path"])
            m = re.match(r"^(/Volumes/[^/]+)", base)
            if m and not os.path.isdir(m.group(1)):
                raise DestinationUnavailable(f"Volume {m.group(1)} is not connected")
        else:
            info = parse_smb_url(d["url"])
            mp = find_smb_mount(info)
            if not mp:
                if not self.mount:
                    raise DestinationUnavailable(f"{info['host']}/{info['share']} is not mounted")
                if not host_reachable(info["host"], info["port"]):
                    raise DestinationUnavailable(f"{info['host']} is not reachable on port {info['port']}")
                if self.notify:
                    self.notify(f"Connecting to {info['host']}/{info['share']} (up to {SMB_MOUNT_TIMEOUT_PROMPT}s). "
                                "If macOS asks you to sign in, check behind other windows.")
                mp = mount_smb(info, SMB_MOUNT_TIMEOUT_PROMPT if self.notify else SMB_MOUNT_TIMEOUT)
                self._mounted_here = mp
            base = os.path.join(mp, info["subpath"]) if info["subpath"] else mp
        if self.create:
            try:
                os.makedirs(base, exist_ok=True)
            except OSError as e:
                raise DestinationUnavailable(f"Cannot create {base}: {e}") from e
        elif not os.path.isdir(base):
            raise DestinationUnavailable(f"{base} does not exist")
        if not os.access(base, os.W_OK) and self.create:
            raise DestinationUnavailable(f"{base} is not writable")
        self.base = base
        return self

    def __exit__(self, *exc):
        if self._mounted_here:
            _run(["diskutil", "unmount", self._mounted_here], timeout=60)


def test_destination(dest, notify=None, scan=False):
    """Check a destination is reachable & writable. Returns a result dict.

    ``scan`` also lists existing backups during the same mount, so the user is
    not asked to sign in a second time.
    """
    t0 = time.time()
    try:
        with MountedDestination(dest, notify=notify) as md:
            probe = os.path.join(md.base, f".bushel-write-test-{os.getpid()}")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
            usage = shutil.disk_usage(md.base)
            res = {"name": dest["name"], "ok": True, "base": md.base, "free_bytes": usage.free,
                   "total_bytes": usage.total, "seconds": round(time.time() - t0, 1), "message": "reachable & writable"}
            if scan:
                try:
                    res["machines"] = scan_machines(md.base)
                except OSError:
                    res["machines"] = []
            return res
    except (BackupError, bc.ConfigError, OSError) as e:
        return {"name": dest["name"], "ok": False, "message": str(e), "seconds": round(time.time() - t0, 1)}


# --------------------------------------------------------------------------
# Mirror
# --------------------------------------------------------------------------
def _unchanged(dst, e):
    try:
        st = os.lstat(dst)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == e.size and abs(st.st_mtime - e.mtime) <= MTIME_TOLERANCE


def _archive(path, dest_dir, archive_dir):
    """Move an existing destination file/dir into the archive (or delete if archive_dir is None)."""
    if archive_dir is None:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.remove(path)
        return
    target = os.path.join(archive_dir, os.path.relpath(path, dest_dir))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.lexists(target):
        target += f".{int(time.time())}"
    os.rename(path, target)


def _ensure_parent(dst, dest_dir, archive_dir):
    parent = os.path.dirname(dst)
    try:
        os.makedirs(parent, exist_ok=True)
        return
    except (FileExistsError, NotADirectoryError):
        pass
    # A path component is a file (it used to be a file, now it's a folder): archive it.
    p = dest_dir
    for part in os.path.relpath(parent, dest_dir).split(os.sep):
        p = os.path.join(p, part)
        if os.path.lexists(p) and not os.path.isdir(p):
            _archive(p, dest_dir, archive_dir)
            break
    os.makedirs(parent, exist_ok=True)


def _under_any(rel, prefixes):
    return any(p in ("", ".") or rel == p or rel.startswith(p + os.sep) for p in prefixes)


def sync_entries(entries, dest_dir, archive_dir=None, dry_run=False, delete=True, progress=None, max_errors=50,
                 protect=(), on_todo=None):
    """Mirror entries into dest_dir. Returns stats. archive_dir=None deletes instead of archiving.

    protect: relative locations that could not be read; what is already at the destination there
    is kept, because "can't see it" is not "it was deleted".
    on_todo(files, bytes): called before copying starts.
    """
    say = progress or (lambda m: None)
    stats = {"files": 0, "bytes": 0, "copied": 0, "copied_bytes": 0, "unchanged": 0,
             "removed": 0, "errors": 0, "error_samples": []}
    files = [e for e in entries if not e.link]
    links = {e.rel: e.link for e in entries if e.link}
    expected = set(e.rel for e in files)
    stats["files"], stats["bytes"] = len(files), sum(e.size for e in files)

    def fail(msg):
        stats["errors"] += 1
        if len(stats["error_samples"]) < max_errors:
            stats["error_samples"].append(msg)

    # 1) removals (also frees space first)
    if delete and os.path.isdir(dest_dir):
        for dirpath, dirnames, filenames in os.walk(dest_dir, topdown=True):
            rel_dir = os.path.relpath(dirpath, dest_dir)
            rel_dir = "" if rel_dir == "." else rel_dir
            for fn in filenames:
                rel = os.path.join(rel_dir, fn) if rel_dir else fn
                if rel == META_FILE or rel in expected:
                    continue
                if protect and _under_any(rel, protect):
                    stats["kept_unreadable"] = stats.get("kept_unreadable", 0) + 1
                    continue
                stats["removed"] += 1
                if not dry_run:
                    try:
                        _archive(os.path.join(dirpath, fn), dest_dir, archive_dir)
                    except OSError as e:
                        fail(f"remove {rel}: {e}")
        if not dry_run:
            for dirpath, dirnames, filenames in os.walk(dest_dir, topdown=False):
                if dirpath != dest_dir:
                    try:
                        os.rmdir(dirpath)  # only succeeds when empty
                    except OSError:
                        pass

    # 2) copies
    todo = [e for e in files if not _unchanged(os.path.join(dest_dir, e.rel), e)]
    stats["unchanged"] = len(files) - len(todo)
    stats["copied"] = len(todo)
    stats["copied_bytes"] = sum(e.size for e in todo)
    if dry_run:
        stats["pending"] = [e.rel for e in todo[:200]]
        return stats
    if on_todo:
        on_todo(len(todo), stats["copied_bytes"])
    last = time.time()
    for i, e in enumerate(todo, 1):
        dst = os.path.join(dest_dir, e.rel)
        tmp = dst + PARTIAL_SUFFIX
        try:
            _ensure_parent(dst, dest_dir, archive_dir)
            # Copy first: if the source can't be read, the good copy must stay in place.
            shutil.copyfile(e.src, tmp, follow_symlinks=False)
            try:
                os.chmod(tmp, stat.S_IMODE(e.mode))
            except OSError:
                pass
            if os.path.lexists(dst):
                _archive(dst, dest_dir, archive_dir)
            os.replace(tmp, dst)
            # After the rename: some SMB servers reset the modified time when a file is renamed,
            # and without it every later run would copy the file again.
            os.utime(dst, (time.time(), e.mtime))
        except OSError as ex:
            fail(f"copy {e.rel}: {ex}")
            try:
                os.remove(tmp)
            except OSError:
                pass
        if time.time() - last > 5:
            say(f"   … {i}/{len(todo)} files")
            last = time.time()

    # 3) metadata that not every filesystem keeps (symlinks, permissions)
    meta = {
        "format": FORMAT_VERSION,
        "symlinks": links,
        "executables": sorted(e.rel for e in files if e.mode & 0o111),
        "modes": {e.rel: oct(m) for e in files
                  for m in (stat.S_IMODE(e.mode) & 0o777,) if m not in (0o644, 0o755)},
    }
    try:
        os.makedirs(dest_dir, exist_ok=True)
        with open(os.path.join(dest_dir, META_FILE), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
    except OSError as ex:
        fail(f"write {META_FILE}: {ex}")
    return stats


def prune_archives(changed_root, keep_days, now=None):
    """Delete changed/<stamp> folders older than keep_days. Returns removed names."""
    removed = []
    if not os.path.isdir(changed_root):
        return removed
    cutoff = (now or datetime.now()) - timedelta(days=keep_days)
    for name in sorted(os.listdir(changed_root)):
        try:
            ts = datetime.strptime(name, STAMP_FMT)
        except ValueError:
            continue
        if ts < cutoff:
            shutil.rmtree(os.path.join(changed_root, name), ignore_errors=True)
            removed.append(name)
    return removed


# --------------------------------------------------------------------------
# Secrets bundle
# --------------------------------------------------------------------------
KEYCHAIN_ACCOUNT = "bushel"


def get_passphrase(service):
    rc, out, _ = _run(["security", "find-generic-password", "-s", service, "-a", KEYCHAIN_ACCOUNT, "-w"], timeout=15)
    return out.rstrip("\n") if rc == 0 and out.strip() else None


def set_passphrase(service, passphrase):
    if not passphrase or len(passphrase) < 12:
        raise BackupError("Use a passphrase of at least 12 characters.")
    rc, _, errtxt = _run(["security", "add-generic-password", "-U", "-s", service, "-a", KEYCHAIN_ACCOUNT,
                          "-l", "Bushel backup secrets", "-w", passphrase], timeout=15)
    if rc != 0:
        raise BackupError(f"Could not store the passphrase in the Keychain: {errtxt.strip()}")
    return True


def has_passphrase(service):
    rc, _, _ = _run(["security", "find-generic-password", "-s", service, "-a", KEYCHAIN_ACCOUNT], timeout=15)
    return rc == 0


def secrets_fingerprint(entries):
    h = hashlib.sha256()
    for e in sorted(entries, key=lambda x: x.rel):
        h.update(e.rel.encode() + b"\0" + str(stat.S_IMODE(e.mode)).encode() + b"\0")
        try:
            with open(e.src, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            h.update(b"<unreadable>")
    return h.hexdigest()


def create_secrets_image(entries, passphrase, out_path):
    """Pack entries (home-relative) into an AES-256 encrypted, compressed disk image."""
    work = tempfile.mkdtemp(prefix="bushel-secrets-")
    os.chmod(work, 0o700)
    try:
        root = os.path.join(work, "Bushel Secrets")
        home_dir = os.path.join(root, "home")
        os.makedirs(home_dir, mode=0o700)
        listing = []
        for e in entries:
            dst = os.path.join(home_dir, e.rel)
            os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
            try:
                shutil.copy2(e.src, dst)
                listing.append({"path": e.rel, "mode": oct(stat.S_IMODE(e.mode)), "size": e.size})
            except OSError:
                continue
        with open(os.path.join(root, "secrets-index.json"), "w", encoding="utf-8") as f:
            json.dump({"format": FORMAT_VERSION, "created_at": now_iso(), "files": listing}, f, indent=1)
        tmp_img = os.path.join(work, "bundle.dmg")
        rc, _, errtxt = _run(
            ["hdiutil", "create", "-quiet", "-encryption", "AES-256", "-stdinpass", "-srcfolder", root,
             "-volname", SECRETS_VOLNAME, "-format", "UDZO", tmp_img],
            timeout=600, input_bytes=passphrase.encode("utf-8"),
        )
        if rc != 0:
            raise BackupError(f"hdiutil create failed: {errtxt.strip() if isinstance(errtxt, str) else errtxt}")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        shutil.copyfile(tmp_img, out_path + PARTIAL_SUFFIX)
        os.replace(out_path + PARTIAL_SUFFIX, out_path)
        return {"path": out_path, "files": len(listing), "bytes": os.path.getsize(out_path)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def list_secret_bundles(secrets_dir):
    if not os.path.isdir(secrets_dir):
        return []
    return sorted(n for n in os.listdir(secrets_dir) if re.fullmatch(r"secrets-\d{8}-\d{6}\.dmg", n))


def prune_secret_bundles(secrets_dir, keep):
    bundles = list_secret_bundles(secrets_dir)
    removed = []
    for name in bundles[:-keep] if keep > 0 else []:
        try:
            os.remove(os.path.join(secrets_dir, name))
            removed.append(name)
        except OSError:
            pass
    return removed


# --------------------------------------------------------------------------
# Run
# --------------------------------------------------------------------------
def machine_root(base, machine_id):
    return os.path.join(base, machine_id)


def _bushel_version():
    try:
        from channel_manager import get_channel_status
        ch = get_channel_status()
        return {"channel": ch.get("active_channel"), "tag": ch.get("current_tag") or ch.get("tag")}
    except Exception:
        return {}


AUTO_LOW_MAX_FILES = 200
AUTO_LOW_MAX_BYTES = 200 * 1024 * 1024
UNREADABLE_HINT = ("Earlier copies at the destination were kept. Give the program running the backup access in "
                   "System Settings → Privacy & Security, or leave the location out (paths.exclude; for a "
                   "Photos library: `bushel backup photos skip`).")


def set_low_priority(on):
    """Turn macOS background throttling of this process on or off. Returns False when unsupported."""
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        # PRIO_DARWIN_PROCESS = 4, PRIO_DARWIN_BG = 0x1000, 0 = this process
        return libc.setpriority(4, 0, 0x1000 if on else 0) == 0
    except (OSError, AttributeError):
        return False


def wants_low_priority(mode, scheduled, first, files=0, num_bytes=0):
    """Manual runs are always normal; auto is low only for small, routine scheduled copies."""
    if not scheduled or mode == "normal":
        return False
    if mode == "low":
        return True
    return not first and files <= AUTO_LOW_MAX_FILES and num_bytes <= AUTO_LOW_MAX_BYTES


def backup_destination(cfg, dest, plan, stamp, dry_run=False, progress=None, state=None, on_todo=None):
    """Back up the planned categories to one (already resolved) destination base."""
    say = progress or (lambda m: None)
    mid = bc.resolve_machine_id(cfg)
    cats = [c for c in bc.categories_for_destination(cfg, dest) if c in plan["categories"]]
    result = {"name": dest["name"], "categories": {}, "errors": 0}
    with MountedDestination(dest, create=not dry_run) if not dry_run else _DryDest(dest) as md:
        root = machine_root(md.base, mid) if md.base else None
        result["base"] = root
        result["unreadable"] = 0
        keep = int(dest.get("keep_changed_days", 30))
        archive_root = os.path.join(root, "changed", stamp) if root else None
        for cat in cats:
            if cat == "secrets":
                continue
            entries = plan["categories"][cat]["entries"]
            unreadable = plan["categories"][cat].get("unreadable", [])
            say(f"→ [{dest['name']}] {bc.CATEGORY_LABELS.get(cat, cat)}: {len(entries)} files, "
                f"{human_bytes(plan['categories'][cat]['bytes'])}")
            if root is None:
                st = {"files": len(entries), "bytes": plan["categories"][cat]["bytes"], "dry_run": True,
                      "note": "destination not mounted for dry run; showing selection only"}
            else:
                st = sync_entries(
                    entries,
                    os.path.join(root, "current", cat),
                    archive_dir=os.path.join(archive_root, cat) if keep > 0 else None,
                    dry_run=dry_run,
                    progress=say,
                    protect=[p["rel"] for p in unreadable] + plan["categories"][cat].get("keep", []),
                    on_todo=on_todo,
                )
            st["notes"] = plan["categories"][cat].get("notes", [])
            st["unreadable"] = [p["path"] for p in unreadable]
            result["categories"][cat] = st
            result["errors"] += st.get("errors", 0)
            result["unreadable"] += len(unreadable)

        if "secrets" in cats:
            entries = plan["categories"]["secrets"]["entries"]
            sec_state = (state or {}).get("destinations", {}).get(dest["name"], {})
            st = {"files": len(entries), "bytes": plan["categories"]["secrets"]["bytes"]}
            secrets_dir = os.path.join(root, "secrets") if root else None
            unreadable = plan["categories"]["secrets"].get("unreadable", [])
            st["notes"] = plan["categories"]["secrets"].get("notes", [])
            st["unreadable"] = [p["path"] for p in unreadable]
            result["unreadable"] += len(unreadable)
            if not dry_run:
                fp = secrets_fingerprint(entries)
                existing = list_secret_bundles(secrets_dir)
                if fp == sec_state.get("secrets_fingerprint") and existing:
                    st.update({"status": "unchanged", "bundle": existing[-1]})
                else:
                    pw = get_passphrase(cfg["secrets"]["keychain_service"])
                    if not pw:
                        st.update({"status": "error", "errors": 1,
                                   "message": "No secrets passphrase in the Keychain; run "
                                              "`bushel backup secrets set-passphrase`."})
                        result["errors"] += 1
                    else:
                        say(f"→ [{dest['name']}] Encrypting {len(entries)} secret file(s)…")
                        try:
                            img = create_secrets_image(entries, pw, os.path.join(secrets_dir, f"secrets-{stamp}.dmg"))
                            st.update({"status": "created", "bundle": os.path.basename(img["path"]),
                                       "image_bytes": img["bytes"]})
                            # Never let an incomplete bundle push out older, complete ones.
                            st["pruned"] = [] if unreadable else prune_secret_bundles(
                                secrets_dir, int(cfg["secrets"].get("keep_bundles", 5)))
                            result["secrets_fingerprint"] = fp
                        except BackupError as e:
                            st.update({"status": "error", "errors": 1, "message": str(e)})
                            result["errors"] += 1
            else:
                st["status"] = "dry_run"
                st["pending"] = [e.rel for e in entries[:200]]
            result["categories"]["secrets"] = st

        if not dry_run and root:
            result["pruned_changed"] = prune_archives(os.path.join(root, "changed"), keep)
            manifest = {
                "format": FORMAT_VERSION,
                "machine_id": mid,
                "created_at": now_iso(),
                "profile": dest.get("profile"),
                "bushel": _bushel_version(),
                "macos": _run(["sw_vers", "-productVersion"], timeout=5)[1].strip(),
                "categories": {c: {k: v for k, v in s.items() if k in ("files", "bytes", "status", "bundle", "notes", "unreadable")}
                               for c, s in result["categories"].items()},
                "workspace_roots": [home_rel(p) for p in expand_items(cfg["workspaces"].get("roots"))],
                "secrets_bundles": list_secret_bundles(os.path.join(root, "secrets")),
                "manual_apps": plan.get("inventory", {}).get("manual_apps", []),
            }
            with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)
            result["manifest"] = manifest
    return result


class _DryDest:
    """Dry runs use an already-mounted destination if present, but never mount or create."""

    def __init__(self, dest):
        self.dest, self.base = dest, None

    def __enter__(self):
        try:
            md = MountedDestination(self.dest, create=False, mount=False).__enter__()
            self.base = md.base
        except (BackupError, bc.ConfigError):
            self.base = None
        return self

    def __exit__(self, *exc):
        pass


def on_ac_power():
    rc, out, _ = _run(["pmset", "-g", "batt"], timeout=5)
    return rc != 0 or "AC Power" in out


def run_backup(cfg=None, dest_names=None, categories=None, dry_run=False, scheduled=False, progress=None, now=None):
    """Run a backup to the selected destinations. Returns a result dict (never raises for per-destination errors)."""
    import backup_schedule

    say = progress or (lambda m: None)
    cfg = cfg or bc.load_config()
    now = now or datetime.now().astimezone()
    stamp = now.strftime(STAMP_FMT)
    state = load_state()
    result = {"started_at": now_iso(), "dry_run": dry_run, "scheduled": scheduled,
              "machine_id": bc.resolve_machine_id(cfg), "destinations": [], "success": True}

    dests = [d for d in cfg["destinations"] if d.get("enabled", True)]
    if dest_names:
        for n in dest_names:
            bc.get_destination(cfg, n)
        dests = [d for d in cfg["destinations"] if d["name"] in dest_names]
    if not dests:
        raise bc.ConfigError("No backup destinations configured (`bushel backup dest add ...`).")
    if categories:
        bad = [c for c in categories if c not in bc.CATEGORY_IDS]
        if bad:
            raise bc.ConfigError(f"Unknown category: {', '.join(bad)} (valid: {', '.join(bc.CATEGORY_IDS)})")

    if scheduled:
        sch = cfg["schedule"]
        if not sch.get("enabled", True):
            result["message"] = "Scheduled backups are disabled."
            return result
        if sch.get("require_ac_power") and not on_ac_power():
            result["message"] = "On battery power; waiting for AC power."
            return result
        due = [d for d in dests
               if backup_schedule.is_due(now, sch, state["destinations"].get(d["name"], {}),
                                         state.get("schedule_installed_at"))]
        if not due:
            result["message"] = "Nothing due."
            return result
        dests = due

    priority = cfg["schedule"].get("priority", "auto")
    first = any(not (state["destinations"].get(d["name"], {}).get("last_finished")
                     or state["destinations"].get(d["name"], {}).get("last_success")) for d in dests)
    if not scheduled:
        return _run_backup(cfg, dests, categories, dry_run, scheduled, say, stamp, state, result)

    current = [None]

    def use(low):
        if low != current[0]:
            current[0] = low
            set_low_priority(low)
            say(f"🐢 Low priority ({priority})" if low else f"🐇 Normal priority ({priority})")

    use(wants_low_priority(priority, scheduled, first))

    def on_todo(files, num_bytes):
        use(wants_low_priority(priority, scheduled, first, files, num_bytes))

    try:
        return _run_backup(cfg, dests, categories, dry_run, scheduled, say, stamp, state, result, on_todo)
    finally:
        if current[0]:
            set_low_priority(False)


def _run_backup(cfg, dests, categories, dry_run, scheduled, say, stamp, state, result, on_todo=None):
    with RunLock():
        union = set()
        for d in dests:
            union.update(bc.categories_for_destination(cfg, d))
        if categories:
            union &= set(categories)
        if not union:
            raise bc.ConfigError("No categories selected (check [categories] and destination profiles).")

        staging = tempfile.mkdtemp(prefix="bushel-backup-")
        try:
            skip = []
            for d in cfg["destinations"]:
                if d["type"] == "folder":
                    skip.append(bc.expand_home(d["path"]))
            t0 = time.time()
            plan = build_plan(cfg, union, staging, skip_abs=skip, progress=say)
            result["plan_seconds"] = round(time.time() - t0, 1)
            result["selection"] = {c: {"files": v["files"], "bytes": v["bytes"], "notes": v["notes"]}
                                   for c, v in plan["categories"].items()}
            for d in dests:
                dcfg = dict(d)
                t1 = time.time()
                entry = {"name": d["name"], "type": d["type"], "profile": d.get("profile")}
                dstate = state["destinations"].setdefault(d["name"], {})
                try:
                    if categories:
                        cfg_cats = dict(cfg, categories={c: (c in categories) for c in bc.CATEGORY_IDS})
                    else:
                        cfg_cats = cfg
                    r = backup_destination(cfg_cats, dcfg, plan, stamp, dry_run=dry_run, progress=say, state=state,
                                           on_todo=on_todo)
                    entry.update(r)
                    issues = []
                    if r["unreadable"]:
                        issues.append(f"incomplete: {r['unreadable']} location(s) could not be read. {UNREADABLE_HINT}")
                    if r["errors"]:
                        issues.append(f"{r['errors']} error(s)")
                    entry["status"] = "partial" if issues else "ok"
                    entry["message"] = "; ".join(issues) or "completed"
                except DestinationUnavailable as e:
                    entry.update({"status": "unavailable", "message": str(e)})
                except (BackupError, OSError) as e:
                    entry.update({"status": "failed", "message": str(e)})
                entry["duration_seconds"] = round(time.time() - t1, 1)
                result["destinations"].append(entry)
                if entry["status"] != "ok":
                    result["success"] = False
                say(f"{'✅' if entry['status'] == 'ok' else '⚠️'} [{d['name']}] {entry['status']}: {entry['message']}")
                if not dry_run:
                    dstate["last_attempt"] = now_iso()
                    dstate["status"] = entry["status"]
                    dstate["message"] = entry["message"]
                    dstate["duration_seconds"] = entry["duration_seconds"]
                    dstate["scheduled"] = scheduled
                    if entry["status"] in ("ok", "partial") and not categories:
                        dstate["last_finished"] = dstate["last_attempt"]  # what the schedule goes by
                        if entry["status"] == "ok":
                            dstate["last_success"] = dstate["last_attempt"]
                    if entry.get("secrets_fingerprint"):
                        dstate["secrets_fingerprint"] = entry["secrets_fingerprint"]
                    totals = {"files": 0, "bytes": 0, "copied": 0, "copied_bytes": 0}
                    for s in entry.get("categories", {}).values():
                        for k in totals:
                            totals[k] += s.get(k, 0) or 0
                    dstate["totals"] = totals
                    entry["totals"] = totals
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    result["finished_at"] = now_iso()
    if not dry_run:
        state["last_run"] = {k: result[k] for k in ("started_at", "finished_at", "success", "scheduled")}
        state["last_run"]["destinations"] = {d["name"]: d["status"] for d in result["destinations"]}
        save_state(state)
    return result


# --------------------------------------------------------------------------
# Status / list / verify / audit
# --------------------------------------------------------------------------
def get_backup_status(cfg=None):
    import backup_schedule

    try:
        cfg = cfg or bc.load_config()
        cfg_error = None
    except bc.ConfigError as e:
        cfg, cfg_error = bc.default_config(), str(e)
    state = load_state()
    now = datetime.now().astimezone()
    dests = []
    for d in cfg["destinations"]:
        s = state["destinations"].get(d["name"], {})
        dests.append({
            "name": d["name"],
            "type": d["type"],
            "target": d.get("url") or d.get("path"),
            "profile": d.get("profile"),
            "enabled": d.get("enabled", True),
            "keep_changed_days": d.get("keep_changed_days"),
            "last_success": s.get("last_success"),
            "last_attempt": s.get("last_attempt"),
            "status": s.get("status") or "never",
            "message": s.get("message", ""),
            "totals": s.get("totals", {}),
            "due": backup_schedule.is_due(now, cfg["schedule"], s, state.get("schedule_installed_at")) if d.get("enabled", True) else False,
        })
    sch = cfg["schedule"]
    return {
        "config_path": bc.get_config_path(),
        "config_exists": os.path.exists(bc.get_config_path()),
        "config_error": cfg_error,
        "excludes_path": bc.get_excludes_path(),
        "machine_id": bc.resolve_machine_id(cfg),
        "schedule": dict(sch, description=backup_schedule.describe(sch),
                         installed=backup_schedule.is_installed(), loaded=backup_schedule.is_loaded()),
        "categories": dict(cfg["categories"]),
        "workspaces": dict(cfg["workspaces"]),
        "destinations": dests,
        "passphrase_set": has_passphrase(cfg["secrets"]["keychain_service"]),
        "running": is_running(),
        "last_run": state.get("last_run"),
    }


def scan_machines(base):
    """Machines (and their manifests) under a mounted destination folder."""
    out = []
    for name in sorted(os.listdir(base)):
        mpath = os.path.join(base, name, "manifest.json")
        if os.path.isfile(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as f:
                    man = json.load(f)
            except (OSError, ValueError):
                man = {}
            changed = os.path.join(base, name, "changed")
            out.append({
                "machine_id": name,
                "created_at": man.get("created_at"),
                "profile": man.get("profile"),
                "categories": man.get("categories", {}),
                "secrets_bundles": man.get("secrets_bundles", []),
                "history": sorted(os.listdir(changed)) if os.path.isdir(changed) else [],
            })
    return out


def list_backups(dest):
    """Machines (and their manifests) stored at a destination."""
    with MountedDestination(dest, create=False) as md:
        return {"destination": dest["name"], "base": md.base, "machines": scan_machines(md.base)}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_destination(cfg, dest, checksum=False, progress=None):
    """Compare the current selection with what's stored at the destination."""
    staging = tempfile.mkdtemp(prefix="bushel-verify-")
    try:
        cats = [c for c in bc.categories_for_destination(cfg, dest) if c not in ("inventory", "secrets")]
        plan = build_plan(cfg, cats, staging, progress=progress)
        out = {"name": dest["name"], "categories": {}, "drift": 0, "unreadable": 0}
        with MountedDestination(dest, create=False) as md:
            root = machine_root(md.base, bc.resolve_machine_id(cfg))
            for cat in cats:
                entries = plan["categories"][cat]["entries"]
                unreadable = plan["categories"][cat].get("unreadable", [])
                st = sync_entries(entries, os.path.join(root, "current", cat), dry_run=True,
                                  protect=[p["rel"] for p in unreadable] + plan["categories"][cat].get("keep", []))
                mismatched = []
                if checksum:
                    for e in entries:
                        dst = os.path.join(root, "current", cat, e.rel)
                        if e.link or not _unchanged(dst, e):
                            continue
                        try:
                            if _sha256(e.src) != _sha256(dst):
                                mismatched.append(e.rel)
                        except OSError:
                            mismatched.append(e.rel)
                drift = st["copied"] + st["removed"] + len(mismatched)
                out["categories"][cat] = {"files": st["files"], "missing_or_changed": st["copied"],
                                          "extra": st["removed"], "checksum_mismatch": len(mismatched),
                                          "unreadable": [p["path"] for p in unreadable],
                                          "samples": (st.get("pending") or [])[:20] + mismatched[:20]}
                out["drift"] += drift
                out["unreadable"] += len(unreadable)
            secrets_dir = os.path.join(root, "secrets")
            out["secrets_bundles"] = list_secret_bundles(secrets_dir)
        out["ok"] = out["drift"] == 0 and not out["unreadable"]
        return out
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def find_git_repos(roots, cfg, max_depth=5):
    dep = RuleSet.from_lines(bc.read_excludes())
    repos, plain = [], []
    for root in expand_items(roots):
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            depth = os.path.relpath(dirpath, root).count(os.sep) + (0 if dirpath == root else 1)
            if ".git" in dirnames or ".git" in filenames:
                repos.append(dirpath)
            rel = os.path.relpath(dirpath, root)
            dirnames[:] = [d for d in dirnames
                           if d != ".git" and depth < max_depth
                           and not is_ignored([dep], d if rel == "." else os.path.join(rel, d), True)
                           and not os.path.islink(os.path.join(dirpath, d))]
        for child in sorted(os.listdir(root)):
            cp = os.path.join(root, child)
            if os.path.isdir(cp) and not child.startswith(".") and not any(
                    r == cp or r.startswith(cp + os.sep) for r in repos):
                plain.append(cp)
    return sorted(set(repos)), plain


def repo_health(path):
    def g(*args, timeout=30):
        return _run(["git", "-C", path, *args], timeout=timeout)

    rc, remotes, _ = g("remote")
    _, porcelain, _ = g("status", "--porcelain")
    _, unpushed, _ = g("log", "--branches", "--not", "--remotes", "--oneline")
    _, stashes, _ = g("stash", "list")
    _, branch, _ = g("rev-parse", "--abbrev-ref", "HEAD")
    info = {
        "path": home_rel(path),
        "branch": branch.strip(),
        "remotes": [r for r in remotes.split() if r],
        "dirty": len([ln for ln in porcelain.splitlines() if ln.strip()]),
        "unpushed_commits": len([ln for ln in unpushed.splitlines() if ln.strip()]),
        "stashes": len([ln for ln in stashes.splitlines() if ln.strip()]),
    }
    issues = []
    if not info["remotes"]:
        issues.append("no remote")
    if info["dirty"]:
        issues.append(f"{info['dirty']} uncommitted change(s)")
    if info["unpushed_commits"]:
        issues.append(f"{info['unpushed_commits']} unpushed commit(s)")
    if info["stashes"]:
        issues.append(f"{info['stashes']} stash(es)")
    info["issues"] = issues
    return info


def audit(cfg=None, include_sizes=True, progress=None):
    """Pre-migration readiness report."""
    say = progress or (lambda m: None)
    cfg = cfg or bc.load_config()
    report = {"warnings": [], "machine_id": bc.resolve_machine_id(cfg)}

    say("🔎 Checking git repositories…")
    repos, plain = find_git_repos(cfg["workspaces"].get("roots"), cfg)
    health = [repo_health(r) for r in repos]
    report["repos"] = health
    report["repos_with_issues"] = [h for h in health if h["issues"]]
    report["non_git_folders"] = [home_rel(p) for p in plain]
    if report["repos_with_issues"]:
        report["warnings"].append(
            f"{len(report['repos_with_issues'])} repo(s) have unpushed/uncommitted work or no remote "
            "(they ARE backed up, but push them too for safety).")

    say("📱 Classifying installed applications…")
    apps = application_report()
    report["applications"] = {"counts": apps["counts"], "manual": apps["manual"]}
    if apps["manual"]:
        report["warnings"].append(f"{len(apps['manual'])} app(s) were installed manually and must be reinstalled "
                                  "by hand (or added to the optional catalog).")

    svc = cfg["secrets"]["keychain_service"]
    report["passphrase_set"] = has_passphrase(svc)
    if cfg["categories"].get("secrets") and not report["passphrase_set"]:
        report["warnings"].append("No secrets passphrase set: run `bushel backup secrets set-passphrase`.")
    if not cfg["destinations"]:
        report["warnings"].append("No destinations configured: `bushel backup dest add ...`.")

    state = load_state()
    report["destinations"] = []
    for d in cfg["destinations"]:
        s = state["destinations"].get(d["name"], {})
        report["destinations"].append({"name": d["name"], "profile": d.get("profile"),
                                       "last_success": s.get("last_success"), "status": s.get("status", "never")})
        if not s.get("last_success"):
            report["warnings"].append(f"Destination '{d['name']}' has never completed a backup.")
        elif s.get("status") == "partial":
            report["warnings"].append(f"The last backup to '{d['name']}' was incomplete: {s.get('message', '')}")

    if include_sizes:
        say("📏 Estimating backup size (walking selected folders)…")
        staging = tempfile.mkdtemp(prefix="bushel-audit-")
        try:
            cats = [c for c in bc.CATEGORY_IDS if cfg["categories"].get(c) and c != "inventory"]
            plan = build_plan(cfg, cats, staging)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        sizes = {c: {"files": v["files"], "bytes": v["bytes"], "notes": v["notes"]} for c, v in plan["categories"].items()}
        report["sizes"] = sizes
        report["unreadable"] = sorted({p["path"] for v in plan["categories"].values() for p in v["unreadable"]})
        if report["unreadable"]:
            report["warnings"].append(f"{len(report['unreadable'])} location(s) can't be read and would be missing "
                                      f"from a backup run from here: "
                                      f"{', '.join(home_rel(p) for p in report['unreadable'][:5])}")
        report["secret_files"] = [e.rel for e in plan["categories"].get("secrets", {}).get("entries", [])]
        all_entries = [e for c, v in plan["categories"].items() if c != "secrets" for e in v["entries"]]
        report["largest_files"] = [{"path": e.rel, "bytes": e.size}
                                   for e in sorted(all_entries, key=lambda x: -x.size)[:15]]
        total_full = sum(v["bytes"] for c, v in sizes.items())
        total_ess = sum(v["bytes"] for c, v in sizes.items() if c in bc.ESSENTIAL_CATEGORIES)
        report["estimated_bytes"] = {"full": total_full, "essentials": total_ess}
        big = [f for f in report["largest_files"] if f["bytes"] > 1 << 30]
        if big:
            report["warnings"].append(f"{len(big)} file(s) over 1 GB are selected; add a .bushelignore if they're "
                                      "re-creatable.")
    report["ready"] = not report["warnings"]
    return report
