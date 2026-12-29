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
import contextlib
import plistlib
import re
import shlex
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import backup_config as bc
from ignore_rules import RuleSet, is_ignored, matches_any
from state_manager import get_bushel_env, get_default_state_dir

FORMAT_VERSION = 1
META_FILE = ".bushel-meta.json"
SETTINGS_DIR = "bushel-settings"  # inside the inventory: Bushel's backup.toml, backup-excludes & settings.yml
USER_SETTINGS_FILENAME = "settings.yml"
PARTIAL_SUFFIX = ".bushel-partial"
STAMP_FMT = "%Y%m%d-%H%M%S"
MTIME_TOLERANCE = 2.0
INVENTORY_TIMEOUT = 180
FINDER_FILES = (".DS_Store",)  # Finder leaves these everywhere; never selected, never counted
SECRETS_VOLNAME = "Bushel Secrets"


class BackupError(RuntimeError):
    """A backup operation failed (exit code 1)."""


class DestinationUnavailable(BackupError):
    """The destination could not be reached/mounted (counts as a missed run)."""


class MountFailed(DestinationUnavailable):
    """macOS refused or failed to mount a share; worth another try after a wait."""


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
    __slots__ = ("src", "rel", "size", "mtime", "mode", "link", "sqlite")

    def __init__(self, src, rel, size, mtime, mode, link=None):
        self.src, self.rel, self.size, self.mtime, self.mode, self.link = src, rel, size, mtime, mode, link
        self.sqlite = False  # a database in use: copied with SQLite's own backup, not byte by byte

    @property
    def is_dir(self):
        """Only empty folders get an entry: folders with files in them are recreated by those files."""
        return stat.S_ISDIR(self.mode)

    @property
    def is_file(self):
        return not self.link and not self.is_dir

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


SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def is_sqlite(path):
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\0"
    except OSError:
        return False


def sqlite_snapshot(src, dst):
    """Copy a database that may be in use, including changes that are still in its write-ahead log."""
    fd, tmp = tempfile.mkstemp(prefix="bushel-sqlite-")  # local: SQLite's locks don't work on every network share
    os.close(fd)
    try:
        a = b = None
        try:
            a = sqlite3.connect("file:" + urllib.parse.quote(src) + "?mode=ro", uri=True, timeout=30)
            b = sqlite3.connect(tmp)
            a.backup(b)
        except sqlite3.Error as err:
            raise OSError(f"could not copy the database: {err}") from err
        finally:
            for c in (a, b):
                if c is not None:
                    c.close()
        shutil.copyfile(tmp, dst)
    finally:
        for suffix in ("",) + SQLITE_SIDECARS:
            if os.path.exists(tmp + suffix):
                os.remove(tmp + suffix)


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
                 skip_abs=(), excludes_path=None, home_lines=(), claimed=(), private_secrets=False):
        self.home = bc.home_dir()
        self.home_rules = RuleSet.from_lines(cfg["paths"].get("exclude", []))
        self.extra_rules = RuleSet.from_lines(home_lines) if home_lines else None
        self.claimed = set(claimed)  # another category backs these up
        self.private_secrets = private_secrets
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

    def _is_secret(self, path, st):
        name = os.path.basename(path)
        if self.is_secret_name(name):
            return True
        if not self.private_secrets or matches_any(name, self.secret_allow):
            return False
        if matches_any(name.lower(), bc.HOME_SECRET_PATTERNS):
            return True
        parts = os.path.relpath(path, self.home).split(os.sep)
        return (parts[0].startswith(".") and not stat.S_IMODE(st.st_mode) & 0o077
                and st.st_size <= bc.HOME_PRIVATE_MAX
                and os.path.splitext(name)[1].lower() in bc.HOME_PRIVATE_SUFFIXES
                and not matches_any(name.lower(), bc.HOME_PRIVATE_SKIP)
                and not bc.HOME_PRIVATE_SKIP_DIRS & set(parts[:-1]))

    def _home_excluded(self, path, is_dir):
        if path in self.claimed:
            return True
        rel = os.path.relpath(path, self.home) if path.startswith(self.home + os.sep) else None
        if not rel:
            return False
        return (is_ignored([self.home_rules], rel, is_dir)
                or bool(self.extra_rules) and is_ignored([self.extra_rules], rel, is_dir))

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
            if self.route_secrets and stat.S_ISREG(st.st_mode) and self._is_secret(item_abs, st):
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
            if not dirnames and not set(filenames) - set(FINDER_FILES) and not only_secrets:
                try:
                    dst = os.lstat(dirpath)
                    yield Entry(dirpath, os.path.join(prefix, rel_dir) if rel_dir else prefix, 0, dst.st_mtime,
                                dst.st_mode)
                except OSError as err:
                    problem(dirpath, err)
                continue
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

            names = set(filenames)
            for fn in filenames:
                ap = os.path.join(dirpath, fn)
                rel = os.path.join(rel_dir, fn) if rel_dir else fn
                if fn in FINDER_FILES or fn.endswith(PARTIAL_SUFFIX) or is_ignored(rules, rel, False) or self._home_excluded(ap, False):
                    continue
                try:
                    fst = os.lstat(ap)
                except OSError as err:
                    problem(ap, err)
                    continue
                if self.route_secrets and stat.S_ISREG(fst.st_mode) and self._is_secret(ap, fst):
                    self._add_secret(ap, fst)
                    continue
                if only_secrets or git_ignored(ap, False):
                    continue
                base = next((fn[:-len(x)] for x in SQLITE_SIDECARS if fn.endswith(x)), None)
                if base in names and is_sqlite(os.path.join(dirpath, base)):
                    continue  # part of the database's own copy
                e = _entry_for(ap, fst, os.path.join(prefix, rel))
                if not e:
                    continue
                logs = [ap + x for x in ("-wal", "-journal") if fn + x in names]
                if logs and e.is_file and is_sqlite(ap):
                    e.sqlite = True
                    for log in logs:
                        try:
                            e.mtime = max(e.mtime, os.lstat(log).st_mtime)
                        except OSError:
                            pass  # closed since the listing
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


def tool_dirs():
    """Folders with developer tools that a launchd job's PATH doesn't include."""
    h = bc.home_dir()
    dirs = [os.path.join(h, ".cargo/bin"), os.path.join(h, ".local/bin"), os.path.join(h, "go/bin")]
    versions = os.path.join(h, ".nvm/versions/node")
    try:
        with open(os.path.join(h, ".nvm/alias/default"), encoding="utf-8") as f:
            want = f.read().strip().lstrip("v")
    except OSError:
        want = ""
    nodes = sorted((d for d in glob.glob(os.path.join(versions, "v*")) if os.path.isdir(d)),
                   key=lambda d: [int(n) for n in re.findall(r"\d+", os.path.basename(d))])
    default = [d for d in nodes if want and (os.path.basename(d)[1:] + ".").startswith(want + ".")]
    for d in (default or nodes)[-1:]:
        dirs.append(os.path.join(d, "bin"))
    for app in ("Visual Studio Code", "Visual Studio Code - Insiders"):
        dirs.append(f"/Applications/{app}.app/Contents/Resources/app/bin")
    return [d for d in dirs if os.path.isdir(d)]


@contextlib.contextmanager
def tool_path():
    """Make those tools runnable (npm itself needs node on PATH)."""
    before = os.environ.get("PATH")
    os.environ["PATH"] = os.pathsep.join(([before] if before else []) + tool_dirs())
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = before


def sdkman_versions():
    """["java 21.0.1-tem", ...] installed with SDKMAN."""
    root = os.path.join(bc.home_dir(), ".sdkman", "candidates")
    return [f"{os.path.basename(os.path.dirname(d))} {os.path.basename(d)}"
            for d in sorted(glob.glob(os.path.join(root, "*", "*")))
            if os.path.isdir(d) and not os.path.islink(d)]


def nvm_versions():
    """Node versions installed with nvm."""
    return [os.path.basename(d) for d in sorted(glob.glob(os.path.join(bc.home_dir(), ".nvm/versions/node/v*")))]


def go_tools():
    """["module/path@version", ...] for programs installed with `go install`."""
    rc, out, _ = _run(["go", "env", "GOPATH"], timeout=30)
    bin_dir = os.path.join(out.strip().split(os.pathsep)[0], "bin") if rc == 0 and out.strip() else ""
    if not os.path.isdir(bin_dir):
        return []
    _, out, _ = _run(["go", "version", "-m", bin_dir], timeout=60)
    tools, path = [], None
    for ln in out.splitlines():
        parts = ln.split()
        if ln.startswith("\tpath\t") and len(parts) > 1:
            path = parts[1]
        elif ln.startswith("\tmod\t") and path and len(parts) > 2:
            tools.append(f"{path}@{parts[2] if parts[2].startswith('v') else 'latest'}")
            path = None
    return tools


def _usable_anyway(fname, out):
    """Output worth keeping although the command failed, or None."""
    if fname == "npm-global.json":  # npm exits 1 for peer dependency complaints, with a complete list
        try:
            return out if "dependencies" in json.loads(out) else None
        except ValueError:
            return None
    if fname == "pipx.txt":  # fails when a package's Python is gone; the packages are still listed on disk
        rc, root, _ = _run(["pipx", "environment", "--value", "PIPX_LOCAL_VENVS"], timeout=30)
        names = sorted(os.listdir(root.strip())) if rc == 0 and os.path.isdir(root.strip()) else []
        return "".join(n + "\n" for n in names if not n.startswith(".")) or None
    return None


def generate_inventory(out_dir):
    """Write the software inventory into out_dir. Returns a summary dict.

    failed: [{"file", "command", "error"}] for every list that could not be made (or only in part).
    """
    os.makedirs(out_dir, exist_ok=True)
    produced, failed = [], []

    def fail(fname, cmd, rc, errtxt):
        last = [ln.strip() for ln in (errtxt or "").splitlines() if ln.strip()]
        failed.append({"file": fname, "command": " ".join(cmd[:3]), "error": (last[0] if last else f"exit code {rc}")[:200]})

    def keep(fname, text):
        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
            f.write(text)
        produced.append(fname)

    with tool_path():
        if shutil.which("brew"):
            cmd = ["brew", "bundle", "dump", "--force", "--file", os.path.join(out_dir, "Brewfile")]
            rc, _, errtxt = _run(cmd, timeout=INVENTORY_TIMEOUT)
            if rc == 0:
                produced.append("Brewfile")
            else:
                fail("Brewfile", cmd, rc, errtxt)
        for fname, cmd in INVENTORY_COMMANDS:
            if not shutil.which(cmd[0]):
                continue
            rc, out, errtxt = _run(cmd, timeout=INVENTORY_TIMEOUT)
            if rc == 0:
                if out.strip():
                    keep(fname, out)
                continue
            if fname == "crontab.txt" and "no crontab" in errtxt:
                continue
            text = _usable_anyway(fname, out)
            if text:
                keep(fname, text)
            fail(fname, cmd, rc, errtxt or out)
        for fname, lines in (("sdkman.txt", sdkman_versions()), ("nvm-node.txt", nvm_versions()),
                             ("go-tools.txt", go_tools() if shutil.which("go") else [])):
            if lines:
                keep(fname, "\n".join(lines) + "\n")
    report = application_report()
    with open(os.path.join(out_dir, "applications.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    produced.append("applications.json")
    import macos_settings
    try:
        if macos_settings.capture(os.path.join(out_dir, macos_settings.FILENAME)):
            produced.append(macos_settings.FILENAME)
    except (OSError, TypeError, ValueError, OverflowError) as e:
        fail(macos_settings.FILENAME, ["defaults", "export"], 1, str(e))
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
    return {"files": produced, "failed": failed, "manual_apps": [a["name"] for a in report["manual"]]}


def copy_bushel_settings(out_dir):
    """Save Bushel's own settings: backup.toml, backup-excludes and settings.yml (schedule, channel,
    updates). A password typed into an smb:// URL is never copied."""
    import user_settings

    done = []
    for path, name in ((bc.get_config_path(), None), (bc.get_excludes_path(), None),
                       (user_settings.settings_path(), USER_SETTINGS_FILENAME)):
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        name = name or os.path.basename(path)
        os.makedirs(out_dir, exist_ok=True)
        text = re.sub(r"(smb://[^:@/\s\"']*):[^/\s\"']*@", r"\1@", text)
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            f.write(text)
        done.append(name)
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
def claimed_paths(cfg):
    """What the other categories look after (even when they are off), so the home category leaves it alone."""
    p = cfg["paths"]
    items = (list(p.get("dotfiles", [])) + list(p.get("app_configs", [])) + bc.BUILTIN_APP_CONFIGS
             + list(p.get("user_data", [])) + list(p.get("shell_history", [])) + list(cfg["workspaces"].get("roots", []))
             + list(cfg["secrets"].get("paths", [])) + bc.BUILTIN_SECRET_PATHS)
    return set(expand_items(items))


def select_home(cfg, walker, say=lambda m: None):
    """(entries, undecided) for everything in home that no other category has."""
    home, entries, undecided = bc.home_dir(), [], []
    decided = {str(i).strip("/").split("/")[0] for i in cfg["home"].get("include", []) if "/" not in str(i).strip("/")}
    limit = cfg["home"].get("limit_mb", bc.HOME_LIMIT_MB) << 20
    try:
        names = sorted(os.listdir(home))
    except OSError as err:
        note_problem(walker.problems, home, "", err)
        return [], []
    for name in names:
        if name in FINDER_FILES:
            continue
        start = len(walker.problems)
        found = list(walker.walk(os.path.join(home, name)))
        size = sum(e.size for e in found)
        if size > limit and name not in decided:
            undecided.append({"path": name, "bytes": size, "files": sum(1 for e in found if not e.is_dir)})
            del walker.problems[start:]  # not copied, so nothing in it can be missing from the copy
            say(f"❓ {name} ({human_bytes(size)}) is not backed up until you decide: bushel backup home")
            continue
        entries.extend(found)
    return entries, undecided


def photos_notes(entries, walker):
    """Say plainly what is, and isn't, protected for each Photos library."""
    notes = [f"Photos library skipped by choice: {rel}. It is only safe if it is fully in iCloud Photos or copied "
             "elsewhere. Copies already at the destination are kept but not updated." for rel in walker.kept]
    libs = {}
    for e in entries:
        head, sep, tail = e.rel.partition(bc.PHOTOS_SUFFIX + os.sep)
        if sep and not e.is_dir:
            t = libs.setdefault(head + bc.PHOTOS_SUFFIX, [0, 0])
            if tail.split(os.sep)[0] in ("originals", "Masters"):
                t[0] += 1
                t[1] += e.size
    for rel, (n, size) in libs.items():
        notes.append(f"{rel}: {n} original file(s), {human_bytes(size)}, are on this Mac. With iCloud Photos' "
                     "Optimize Mac Storage, other originals are only in iCloud and are not in this backup. "
                     "Quit Photos during a backup so the copy is consistent.")
    return notes


def _secret_entries(walker, item):
    """Files of one secrets path. Links to files are followed: keys are often kept in a dotfiles folder, and
    the bundle has no links, so they would be lost."""
    base = os.path.realpath(item) if os.path.islink(item) and os.path.isdir(item) else item
    for e in walker.walk(base, dest_prefix=home_rel(item)):
        if e.link:
            try:
                st = os.stat(e.src)
            except FileNotFoundError:
                continue  # a dead link
            except OSError as err:
                note_problem(walker.problems, e.src, e.rel, err)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            e = Entry(e.src, e.rel, st.st_size, st.st_mtime, st.st_mode)
        if e.is_file:
            yield e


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
            "files": sum(1 for e in entries if not e.is_dir),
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
        notes += [f"inventory: `{x['command']}` failed ({x['error']}); "
                  + ("the list was rebuilt from what is on disk" if x["file"] in summary["files"]
                     else f"an earlier {x['file']} is kept") for x in summary["failed"]]
        # a list that failed this time must not delete the one from last time
        finish("inventory", entries, notes,
               keep=[x["file"] for x in summary["failed"] if x["file"] not in summary["files"]])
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
        for item in expand_items(list(paths.get("app_configs") or []) + [
                x for x in bc.BUILTIN_APP_CONFIGS if x not in (paths.get("app_configs") or [])], walker.problems):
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

    # Walked for secrets too: this is where stray keys are, and an essentials destination needs them.
    home_walker, home_problems = None, []
    if "home" in want or ("secrets" in want and cfg["categories"].get("home")):
        say("🏠 Selecting the rest of the home folder…")
        home_walker = Walker(cfg, skip_abs=skip_abs, excludes_path=excludes_path, home_lines=bc.home_rules(cfg),
                             claimed=claimed_paths(cfg), private_secrets=True)
        entries, undecided = select_home(cfg, home_walker, say)
        home_problems = home_walker.problems
        plan["undecided"] = undecided
        if "home" in want:
            finish("home", entries,
                   [f"{u['path']} ({human_bytes(u['bytes'])}) needs a decision and is not backed up: "
                    f"bushel backup home include|exclude {shlex.quote(u['path'])}" for u in undecided],
                   problems=home_problems, keep=[u["path"] for u in undecided])

    if "secrets" in want:
        say("🔐 Collecting secrets…")
        sec_walker = Walker(cfg, use_dependency_excludes=False, use_gitignore=False, route_secrets=False,
                            skip_abs=skip_abs)
        sec = {}
        for item in expand_items(list(cfg["secrets"].get("paths") or []) + [
                x for x in bc.BUILTIN_SECRET_PATHS if x not in (cfg["secrets"].get("paths") or [])],
                sec_walker.problems):
            for e in _secret_entries(sec_walker, item):
                sec[e.rel] = e  # not by source: a linked ~/.ssh and its real folder are both wanted
        for w in (walker, plain_walker, home_walker):
            if w:
                sec.update((e.rel, e) for e in w.secrets.values())
        entries = sorted(sec.values(), key=lambda e: e.rel)
        finish("secrets", entries, problems=sec_walker.problems + ws_problems + home_problems)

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
    """[(host, share, mountpoint)] for mounted SMB volumes, without Time Machine's own mounts."""
    rc, out, _ = _run(["mount"], timeout=10)
    mounts = []
    for ln in out.splitlines():
        m = re.match(r"^//(?:[^@/]*@)?([^/]+)/(.+?) on (.+?) \((smbfs|cifs)", ln)
        if m and not m.group(3).startswith("/Volumes/.timemachine/"):
            mounts.append((m.group(1).lower(), urllib.parse.unquote(m.group(2)).lower(), m.group(3)))
    return mounts


def host_addresses(host):
    """IP addresses of an SMB host; empty when it can't be resolved."""
    # Finder mounts by Bonjour service name, which has no address of its own: the machine is <name>.local
    m = re.fullmatch(r"(.+)\._smb\._tcp\.local\.?", urllib.parse.unquote(host), re.IGNORECASE)
    if m:
        host = m.group(1).replace(" ", "-") + ".local"
    try:
        return {a[4][0] for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return set()


def find_smb_mount(info):
    host = info["host"].lower()
    def short(name):
        # "nas" and "nas.example" are the same machine
        return name if re.fullmatch(r"[0-9.]+", name) or ":" in name else name.split(".")[0]

    mounts = [(h, mp) for h, share, mp in smb_mounts() if share == info["share"].lower()]
    for h, mp in mounts:
        if short(h) == short(host):
            return mp
    # The same machine can be mounted under another name, e.g. its Bonjour name instead of its IP address
    wanted = host_addresses(host) if mounts else set()
    if wanted:
        for h, mp in mounts:
            if wanted & host_addresses(h):
                return mp
    return None


def _oserr_text(e):
    if isinstance(e, (socket.timeout, TimeoutError)) and not e.strerror:
        return "no answer"
    return e.strerror or str(e) or type(e).__name__


def reachability(host, port=445, timeout=3.0):
    """None when the host answers on the port, otherwise the OSError saying why not."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return None
    except OSError as e:
        return e


def host_reachable(host, port=445, timeout=3.0):
    return reachability(host, port, timeout) is None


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
        raise MountFailed(f"Could not mount {info['host']}/{info['share']}: {errtxt.strip() or rc}")
    mp = find_smb_mount(info)
    if not mp:
        # It is mounted, so the only share with this name is the one, unless its host is known to be another machine
        same = [(h, m) for h, share, m in smb_mounts() if share == info["share"].lower()]
        if len(same) == 1 and not host_addresses(same[0][0]):
            mp = same[0][1]
    if not mp:
        raise DestinationUnavailable(f"Mounted {info['host']}/{info['share']} but could not find its mount point")
    return mp


SMB_RETRY_DELAYS = (15, 30)   # unattended: after wake the network can take a while to come back
PROBE_TIMEOUT = 15            # a dead share can hang file calls; past this it is treated as dead
DEAD_MOUNT_ERRNOS = {errno.ENOTCONN, errno.EIO, errno.ETIMEDOUT, errno.ESTALE, errno.EHOSTDOWN,
                     errno.EHOSTUNREACH, errno.ENETDOWN, errno.ENETUNREACH}


def _with_timeout(fn, timeout):
    """Run fn in a daemon thread; raises what it raised, or TimeoutError if it doesn't return in time."""
    box = {}

    def go():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - handed back to the caller
            box["err"] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(errno.ETIMEDOUT, f"no answer in {timeout:g}s")
    if "err" in box:
        raise box["err"]


def probe_share(mp, base, create, timeout=PROBE_TIMEOUT):
    """Check a mounted share works. Returns None, or (message, dead) where dead means the mount itself is gone."""
    step = {"what": "read"}

    def go():
        os.listdir(mp)
        if create:
            step["what"] = "create"
            os.makedirs(base, exist_ok=True)
            step["what"] = "write"
            probe = os.path.join(base, f".bushel-write-test-{os.getpid()}")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
        elif not os.path.isdir(base):
            step["what"] = "missing"

    try:
        _with_timeout(go, timeout)
    except OSError as e:
        dead = isinstance(e, TimeoutError) or e.errno in DEAD_MOUNT_ERRNOS
        if step["what"] == "read":
            return f"{mp} does not respond ({_oserr_text(e)})", dead
        if step["what"] == "create":
            return f"Cannot create {base}: {e}", dead
        return f"{base} is not writable ({_oserr_text(e)})", dead
    if step["what"] == "missing":
        return f"{base} does not exist", False
    return None


def unmount_dead(mp):
    """Unmount a share that stopped working, so macOS can connect it again."""
    if _run(["diskutil", "unmount", mp], timeout=60)[0] != 0:
        _run(["diskutil", "unmount", "force", mp], timeout=60)
    return not os.path.ismount(mp)


def connect_smb(info, timeout=SMB_MOUNT_TIMEOUT, retry=False):
    """Mount a share through macOS, which signs in with the password it keeps in the Keychain.

    Returns (mountpoint, direct_error): direct_error is why Bushel's own connection to the host
    failed when the mount still worked (macOS can refuse a background job the local network).
    Unattended runs wait and try again, for a Mac that has just woken up.
    """
    where = f"{info['host']}/{info['share']}"
    why = err = None
    for delay in (0,) + (SMB_RETRY_DELAYS if retry else ()):
        if delay:
            time.sleep(delay)
            mp = find_smb_mount(info)
            if mp:  # connected meanwhile, e.g. by Finder
                return mp, None
        why = reachability(info["host"], info["port"])
        if why is not None and isinstance(why, (socket.timeout, TimeoutError)):
            err = None
            continue  # no answer at all: not on this network (yet), and macOS would only wait too
        try:
            return mount_smb(info, timeout), why
        except MountFailed as e:
            err = e
    direct = f"{info['host']} is not reachable on port {info['port']} ({_oserr_text(why)})" if why else ""
    if err is None:
        raise DestinationUnavailable(direct or f"Could not connect to {where}")
    if direct:
        raise DestinationUnavailable(f"{direct}, and macOS could not connect to it either: {err}") from err
    raise err


class MountedDestination:
    """Context manager resolving a destination to a writable base folder.

    For SMB shares that were not already mounted, the share is mounted on
    entry and unmounted on exit. A mounted share that stopped working is
    unmounted and connected again (and stays mounted afterwards).
    """

    def __init__(self, dest, create=True, mount=True, notify=None):
        self.dest, self.create, self.mount, self.notify = dest, create, mount, notify
        self.base = None
        self.notes = []
        self._mounted_here = None

    def __enter__(self):
        d = self.dest
        if d["type"] == "folder":
            base = bc.expand_home(d["path"])
            m = re.match(r"^(/Volumes/[^/]+)", base)
            if m and not os.path.isdir(m.group(1)):
                raise DestinationUnavailable(f"Volume {m.group(1)} is not connected")
            if self.create:
                try:
                    os.makedirs(base, exist_ok=True)
                except OSError as e:
                    raise DestinationUnavailable(f"Cannot create {base}: {e}") from e
            elif not os.path.isdir(base):
                raise DestinationUnavailable(f"{base} does not exist")
            if not os.access(base, os.W_OK) and self.create:
                raise DestinationUnavailable(f"{base} is not writable")
        else:
            base = self._enter_smb(parse_smb_url(d["url"]))
        self.base = base
        return self

    def _enter_smb(self, info):
        where = f"{info['host']}/{info['share']}"
        sub = lambda mp: os.path.join(mp, info["subpath"]) if info["subpath"] else mp  # noqa: E731
        reconnected = False
        mp = find_smb_mount(info)
        if mp:
            bad = probe_share(mp, sub(mp), self.create)
            if not bad:
                return sub(mp)
            if not self.mount:
                raise DestinationUnavailable(bad[0])
            self.notes.append(f"{where} was mounted but did not work ({bad[0]}); connected it again")
            if self.notify:
                self.notify(f"{where} is mounted but not working; connecting it again.")
            if not unmount_dead(mp):
                raise DestinationUnavailable(f"{bad[0]}; it could not be unmounted to connect it again")
            reconnected = True
        elif not self.mount:
            raise DestinationUnavailable(f"{where} is not mounted")
        if self.notify:
            self.notify(f"Connecting to {where} (up to {SMB_MOUNT_TIMEOUT_PROMPT}s). "
                        "If macOS asks you to sign in, check behind other windows.")
        before = {m for _, _, m in smb_mounts()}
        mp, direct = connect_smb(info, SMB_MOUNT_TIMEOUT_PROMPT if self.notify else SMB_MOUNT_TIMEOUT,
                                 retry=self.notify is None)
        if direct is not None:
            self.notes.append(f"{info['host']} did not answer Bushel directly on port {info['port']} "
                              f"({_oserr_text(direct)}), but macOS connected to it")
        # macOS reuses a share that is already mounted; that one stays, and so does one the user had
        if mp not in before and not reconnected:
            self._mounted_here = mp
        bad = probe_share(mp, sub(mp), self.create)
        if bad:
            self.__exit__(None, None, None)
            raise DestinationUnavailable(bad[0] + (" (after connecting it again)" if reconnected else ""))
        return sub(mp)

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
def _matches(st, e):
    # A database snapshot needn't have the size of the live file; its time covers the write-ahead log too.
    return (stat.S_ISREG(st.st_mode) and (e.sqlite or st.st_size == e.size)
            and abs(st.st_mtime - e.mtime) <= MTIME_TOLERANCE)


def _unchanged(dst, e):
    try:
        st = os.lstat(dst)
    except OSError:
        return False
    return _matches(st, e)


SCAN_WORKERS = 16


def scan_tree(root, progress=None):
    """({rel: lstat}, [unreadable rel dirs]) for every file under root.

    On a network share each lookup is a round trip, so folders are read in parallel.
    """
    say = progress or (lambda m: None)
    found, bad = {}, []
    if not os.path.isdir(root):
        return found, bad

    def read_dir(rel):
        subdirs, files = [], {}
        try:
            with os.scandir(os.path.join(root, rel) if rel else root) as it:
                for de in it:
                    r = os.path.join(rel, de.name) if rel else de.name
                    try:
                        if de.is_dir(follow_symlinks=False):
                            subdirs.append(r)
                        else:
                            files[r] = de.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        pass
        except FileNotFoundError:
            pass
        except OSError:
            return subdirs, files, rel
        return subdirs, files, None

    last = time.time()
    with ThreadPoolExecutor(SCAN_WORKERS) as pool:
        level = [""]
        while level:
            nxt = []
            for subdirs, files, err in pool.map(read_dir, level):
                nxt.extend(subdirs)
                found.update(files)
                if err is not None:
                    bad.append(err)
                if time.time() - last > 5:
                    say(f"   … checked {len(found)} files at the destination")
                    last = time.time()
            level = nxt
    return found, bad


def _nfc(rel):
    """Some servers hand names back in another Unicode form than they were written in."""
    return unicodedata.normalize("NFC", rel)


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


def read_meta(cat_dir):
    """The recorded metadata of a category folder; missing or damaged parts come back empty."""
    try:
        with open(os.path.join(cat_dir, META_FILE), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    for key, kind in (("symlinks", dict), ("modes", dict), ("executables", list), ("empty_dirs", list)):
        if not isinstance(data.get(key), kind):
            data[key] = kind()
    return data


def _under_any(rel, prefixes):
    return any(p in ("", ".") or rel == p or rel.startswith(p + os.sep) for p in prefixes)


def sync_entries(entries, dest_dir, archive_dir=None, dry_run=False, delete=True, progress=None, max_errors=50,
                 protect=(), on_todo=None, todo_out=None):
    """Mirror entries into dest_dir. Returns stats. archive_dir=None deletes instead of archiving.

    protect: relative locations that could not be read; what is already at the destination there
    is kept, because "can't see it" is not "it was deleted".
    on_todo(files, bytes): called before copying starts.
    todo_out: a list that receives the entries that need copying.
    """
    say = progress or (lambda m: None)
    stats = {"files": 0, "bytes": 0, "copied": 0, "copied_bytes": 0, "unchanged": 0,
             "removed": 0, "errors": 0, "error_samples": []}
    files = [e for e in entries if e.is_file]
    links = {e.rel: e.link for e in entries if e.link}
    expected = set(_nfc(e.rel) for e in files)
    stats["files"], stats["bytes"] = len(files), sum(e.size for e in files)

    def fail(msg):
        stats["errors"] += 1
        if len(stats["error_samples"]) < max_errors:
            stats["error_samples"].append(msg)

    present, bad_dirs = scan_tree(dest_dir, say)
    for rel in bad_dirs:
        fail(f"read {os.path.join(dest_dir, rel)}: could not list this folder at the destination")

    # 1) removals (also frees space first)
    if delete:
        for rel in present:
            if rel == META_FILE or _nfc(rel) in expected:
                continue
            finder = os.path.basename(rel) in FINDER_FILES
            if not finder and protect and _under_any(rel, protect):
                stats["kept_unreadable"] = stats.get("kept_unreadable", 0) + 1
                continue
            if not finder:
                stats["removed"] += 1
            if not dry_run:
                try:
                    _archive(os.path.join(dest_dir, rel), dest_dir, None if finder else archive_dir)
                except OSError as e:
                    if not finder:
                        fail(f"remove {rel}: {e}")
        if not dry_run and os.path.isdir(dest_dir):
            for dirpath, dirnames, filenames in os.walk(dest_dir, topdown=False):
                if dirpath != dest_dir and not filenames:
                    try:
                        os.rmdir(dirpath)  # only succeeds when empty
                    except OSError:
                        pass

    # 2) copies
    index = {_nfc(rel): st for rel, st in present.items()}

    def same(e):
        st = index.get(_nfc(e.rel))
        if st is None and bad_dirs and _under_any(e.rel, bad_dirs):
            return _unchanged(os.path.join(dest_dir, e.rel), e)
        return st is not None and _matches(st, e)

    todo = [e for e in files if not same(e)]
    if todo_out is not None:
        todo_out.extend(todo)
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
            if e.sqlite:
                sqlite_snapshot(e.src, tmp)
            else:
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
        "empty_dirs": sorted(e.rel for e in entries if e.is_dir),
    }
    meta_path = os.path.join(dest_dir, META_FILE)
    if protect:  # files kept above keep what was recorded about them, too
        old = read_meta(dest_dir)
        for key in ("symlinks", "modes"):
            for rel, v in old[key].items():
                if _under_any(rel, protect):
                    meta[key].setdefault(rel, v)
        for key in ("executables", "empty_dirs"):
            meta[key] = sorted(set(meta[key]) | {r for r in old[key] if _under_any(r, protect)})
    try:
        os.makedirs(dest_dir, exist_ok=True)
        with open(meta_path + PARTIAL_SUFFIX, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        os.replace(meta_path + PARTIAL_SUFFIX, meta_path)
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
        listing, skipped = [], []
        for e in entries:
            dst = os.path.join(home_dir, e.rel)
            os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
            try:
                shutil.copy2(e.src, dst)
                listing.append({"path": e.rel, "mode": oct(stat.S_IMODE(e.mode)), "size": e.size})
            except FileNotFoundError:
                continue  # deleted since the scan
            except OSError as err:
                skipped.append(f"{e.rel}: {err.strerror or err}")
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
        return {"path": out_path, "files": len(listing), "bytes": os.path.getsize(out_path),
                "skipped": skipped}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@contextlib.contextmanager
def open_secrets_image(bundle, passphrase):
    """Mount a bundle read-only from a local copy, so a dropped network share can't cut it off.
    Yields the folder; raises BackupError with the reason when it can't be opened."""
    work = tempfile.mkdtemp(prefix="bushel-secrets-")
    os.chmod(work, 0o700)
    mp = os.path.join(work, "mnt")
    attached = False
    try:
        local = os.path.join(work, "bundle.dmg")
        try:
            shutil.copyfile(bundle, local)
        except OSError as e:
            raise BackupError(f"it could not be read ({e.strerror or e})") from e
        os.mkdir(mp, 0o700)
        rc, _, err = _run(["hdiutil", "attach", "-stdinpass", "-nobrowse", "-readonly", "-mountpoint", mp, local],
                          timeout=300, input_bytes=passphrase.encode("utf-8"))
        if rc != 0:
            err = err.decode("utf-8", "replace") if isinstance(err, bytes) else err
            raise BackupError(f"it does not open with this passphrase ({err.strip()[:200] or f'exit code {rc}'})")
        attached = True
        yield mp
    finally:
        if attached and _run(["hdiutil", "detach", "-quiet", mp], timeout=120)[0] != 0:
            _run(["hdiutil", "detach", "-force", "-quiet", mp], timeout=120)
        if not os.path.ismount(mp):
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
        for note in getattr(md, "notes", []):
            say(f"ℹ️ [{dest['name']}] {note}")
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
                            skipped = img["skipped"]
                            if skipped:
                                st.update({"errors": len(skipped), "error_samples": skipped[:20]})
                                result["errors"] += len(skipped)
                            # Never let an incomplete bundle push out older, complete ones.
                            st["pruned"] = [] if unreadable or skipped else prune_secret_bundles(
                                secrets_dir, int(cfg["secrets"].get("keep_bundles", 5)))
                            if not skipped:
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
                "started_at": datetime.strptime(stamp, STAMP_FMT).astimezone().isoformat(timespec="seconds"),
                "profile": dest.get("profile"),
                "bushel": _bushel_version(),
                "macos": _run(["sw_vers", "-productVersion"], timeout=5)[1].strip(),
                "categories": {c: {k: v for k, v in s.items() if k in ("files", "bytes", "status", "bundle", "notes", "unreadable")}
                               for c, s in result["categories"].items()},
                "workspace_roots": [home_rel(p) for p in expand_items(cfg["workspaces"].get("roots"))],
                "secrets_bundles": list_secret_bundles(os.path.join(root, "secrets")),
                "manual_apps": plan.get("inventory", {}).get("manual_apps", []),
                "undecided": plan.get("undecided", []),
                "inventory_failed": plan.get("inventory", {}).get("failed", []),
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


HOOK_TIMEOUT = 900


def run_hooks(cfg, say):
    """Run the user's pre_backup commands. Returns a message for each one that failed."""
    failed = []
    for cmd in cfg.get("hooks", {}).get("pre_backup", []):
        say(f"🪝 {cmd}")
        rc, _, err = _run(["/bin/sh", "-c", cmd], timeout=HOOK_TIMEOUT)
        if rc != 0:
            lines = (err or "").strip().splitlines()
            failed.append(f"pre-backup command failed ({cmd}): {lines[-1] if lines else f'exit {rc}'}")
            say(f"⚠️  {failed[-1]}")
    return failed


def undecided_items(cfg, state):
    """Large home items from the last run that still have no include/exclude decision."""
    if not cfg["categories"].get("home"):
        return []
    done = {str(i).strip("/") for k in ("include", "exclude") for i in cfg["home"].get(k, [])}
    return [u for u in state.get("undecided", []) if u["path"] not in done]


def scan_home(cfg, progress=None):
    """What the home category would back up right now, by top-level item, whether or not it is on."""
    skip = [bc.expand_home(d["path"]) for d in cfg["destinations"] if d["type"] == "folder"]
    w = Walker(cfg, skip_abs=skip, home_lines=bc.home_rules(cfg), claimed=claimed_paths(cfg), private_secrets=True)
    entries, undecided = select_home(cfg, w, progress or (lambda m: None))
    items = {}
    for e in entries:
        t = items.setdefault(e.rel.split(os.sep)[0], [0, 0])
        t[0] += not e.is_dir
        t[1] += e.size
    return {"items": [{"path": k, "files": n, "bytes": b}
                      for k, (n, b) in sorted(items.items(), key=lambda x: -x[1][1])],
            "files": sum(n for n, _ in items.values()), "bytes": sum(b for _, b in items.values()),
            "undecided": undecided, "secrets": sorted(e.rel for e in w.secrets.values()),
            "unreadable": [p["path"] for p in w.problems]}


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
            hook_errors = [] if dry_run else run_hooks(cfg, say)
            result["hook_errors"] = hook_errors
            plan = build_plan(cfg, union, staging, skip_abs=skip, progress=say)
            result["plan_seconds"] = round(time.time() - t0, 1)
            result["undecided"] = plan.get("undecided", [])
            if "undecided" in plan and not dry_run:
                state["undecided"] = plan["undecided"]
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
                    issues.extend(hook_errors)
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
        sizes = {c: {"files": v["files"], "bytes": v["bytes"], "at": result["finished_at"]}
                 for c, v in result.get("selection", {}).items()}
        state["coverage"] = {**state.get("coverage", {}), **sizes}
        save_state(state)
    return result


# --------------------------------------------------------------------------
# Status / list / verify / audit
# --------------------------------------------------------------------------
def installed_backup_state():
    """The installed Bushel's backup record, when this is a development checkout with its own state."""
    if get_bushel_env() != "local":
        return None
    # The launcher sets BUSHEL_STATE_DIR to the checkout's own folder; any other value was chosen on purpose.
    chosen = os.environ.get("BUSHEL_STATE_DIR")
    own = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".bushel", "state")
    if chosen and os.path.realpath(os.path.expanduser(chosen)) != os.path.realpath(own):
        return None
    try:
        with open(os.path.expanduser("~/.local/state/bushel/backup.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data.get("destinations"), dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def display_state(state=None):
    """(state to show, where it comes from). Never save what this returns."""
    state = state if state is not None else load_state()
    installed = installed_backup_state()
    if installed and not any(v.get("last_attempt") for v in state["destinations"].values()):
        return dict({"last_run": None}, **installed), "installed Bushel"
    return state, "this install"


def get_backup_status(cfg=None):
    import backup_schedule

    try:
        cfg = cfg or bc.load_config()
        cfg_error = None
    except bc.ConfigError as e:
        cfg, cfg_error = bc.default_config(), str(e)
    state = load_state()
    state, source = display_state(state)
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
        "state_source": source,  # "installed Bushel": a checkout showing the installed copy's record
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
        "undecided": undecided_items(cfg, state),
        "home_enabled": bool(cfg["categories"].get("home")),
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


def _changed_after(path, when):
    """True when the file's content or attributes changed on this Mac after `when`."""
    try:
        return os.lstat(path).st_ctime >= when
    except OSError:
        return True  # gone since the scan


def verify_destination(cfg, dest, checksum=False, progress=None):
    """Compare the current selection with what's stored at the destination.

    Files edited since the last backup are reported but are not a problem: the next backup picks them up.
    ok is false for files the last backup should have stored and didn't, for content that doesn't match
    (checksum), and for locations that can't be read.
    """
    say = progress or (lambda m: None)
    staging = tempfile.mkdtemp(prefix="bushel-verify-")
    try:
        cats = [c for c in bc.categories_for_destination(cfg, dest) if c != "secrets"]
        plan = build_plan(cfg, cats, staging, progress=progress)
        out = {"name": dest["name"], "categories": {}, "drift": 0, "problems": 0, "unreadable": 0}
        with MountedDestination(dest, create=False) as md:
            root = machine_root(md.base, bc.resolve_machine_id(cfg))
            try:
                with open(os.path.join(root, "manifest.json"), "r", encoding="utf-8") as f:
                    man = json.load(f)
            except (OSError, ValueError):
                man = {}
            when = parse_iso(man.get("started_at") or man.get("created_at"))
            out["last_backup"] = man.get("created_at")
            for cat in cats:
                entries = plan["categories"][cat]["entries"]
                unreadable = plan["categories"][cat].get("unreadable", [])
                cat_dir = os.path.join(root, "current", cat)
                say(f"🔍 [{dest['name']}] {cat}: comparing {len(entries)} files…")
                todo = []
                st = sync_entries(entries, cat_dir, dry_run=True, progress=say, todo_out=todo,
                                  protect=[p["rel"] for p in unreadable] + plan["categories"][cat].get("keep", []))
                if cat == "inventory":  # rebuilt every run, so only what's missing matters
                    missing = [e for e in todo if not os.path.lexists(os.path.join(cat_dir, e.rel))]
                    later, st["removed"] = [], 0
                else:
                    later = [e for e in todo if when and (_changed_after(e.src, when.timestamp())
                                                          or e.sqlite and e.mtime > when.timestamp())]
                    skip = set(map(id, later))
                    missing = [e for e in todo if id(e) not in skip]
                mismatched = []
                pending = set(map(id, todo))
                check = [e for e in entries if e.is_file and not e.sqlite and id(e) not in pending] if checksum else []
                total, done, last = sum(e.size for e in check), 0, time.time()
                for e in check:
                    try:
                        if _sha256(e.src) != _sha256(os.path.join(cat_dir, e.rel)):
                            mismatched.append(e.rel)
                    except OSError:
                        mismatched.append(e.rel)
                    done += e.size
                    if time.time() - last > 5:
                        say(f"   … {human_bytes(done)} of {human_bytes(total)} checksummed")
                        last = time.time()
                out["categories"][cat] = {"files": st["files"], "missing_or_changed": len(missing),
                                          "changed_since_backup": len(later),
                                          "extra": st["removed"], "checksum_mismatch": len(mismatched),
                                          "unreadable": [p["path"] for p in unreadable],
                                          "errors": st["errors"], "error_samples": st["error_samples"][:5],
                                          "samples": [e.rel for e in missing[:20]] + mismatched[:20]}
                out["drift"] += len(missing) + len(later) + st["removed"] + len(mismatched)
                out["problems"] += len(missing) + len(mismatched) + st["errors"]
                out["unreadable"] += len(unreadable)
            out["secrets_bundles"] = list_secret_bundles(os.path.join(root, "secrets"))
        out["ok"] = not out["problems"] and not out["unreadable"]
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

    state, _ = display_state()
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
        report["undecided"] = plan.get("undecided", [])
        if report["undecided"]:
            report["warnings"].append("Not backed up until you decide (`bushel backup home`): " + ", ".join(
                f"{u['path']} ({human_bytes(u['bytes'])})" for u in report["undecided"]))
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
