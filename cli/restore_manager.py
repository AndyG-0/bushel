#!/usr/bin/env python3
"""
Restore a Bushel backup onto this Mac (shared by the CLI, TUI and GUI).

Order: secrets (decrypt bundle) → inventory (reinstall software, macOS settings) → dotfiles → app configs
→ shell history → workspaces → personal folders → checklist. Secrets come first, so a wrong passphrase
shows at once and an interrupted software install doesn't leave the Mac without its keys.

Safety:
* Idempotent: identical files are skipped, so it can be re-run any time.
* Non-destructive: a differing existing file is kept as ``<file>.bushel-pre-restore``, and with the
  date added if that name is taken (unless ``overwrite``).
* ``dry_run`` reads the backup but changes nothing on this Mac.
"""

import filecmp
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

import backup_config as bc
import backup_manager as bm
import git_signing
import macos_settings as ms
import restore_scripts as rs
from state_manager import get_default_state_dir

PRE_RESTORE_SUFFIX = ".bushel-pre-restore"
FILE_CATEGORIES = ("dotfiles", "app_configs", "shell_history", "workspaces", "user_data", "home")
ORDER = ("secrets", "inventory", "dotfiles", "app_configs", "shell_history", "workspaces", "user_data", "home")
SECRETS_MISSING = "Secrets were NOT restored: SSH keys, credentials, VPN profiles and .env files are missing."
PRIVATE_DIRS = (".ssh", ".gnupg", ".aws", ".kube", ".docker")


class RestoreError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Source selection
# --------------------------------------------------------------------------
def resolve_source(cfg, source):
    """A destination name from the config, an smb:// URL, or a folder path."""
    if not source:
        enabled = [d for d in cfg["destinations"] if d.get("enabled", True)]
        if len(enabled) == 1:
            return enabled[0]
        if not enabled:
            raise bc.ConfigError("Where is the backup? Use --from NAME|smb://host/share/path|/path/to/Bushel")
        raise bc.ConfigError(f"Several destinations configured; pick one with --from "
                             f"({', '.join(d['name'] for d in enabled)})")
    for d in cfg["destinations"]:
        if d["name"] == source:
            return d
    if str(source).startswith("smb://"):
        bm.parse_smb_url(source)
        return {"name": "source", "type": "smb", "url": source}
    path = bc.expand_home(source)
    if not os.path.isdir(path):
        raise bc.ConfigError(f"No destination named '{source}' and no folder at {path}")
    return {"name": "source", "type": "folder", "path": path}


def list_machines(source):
    return bm.list_backups(source)


def _pick_machine(base, machine_id, cfg):
    machines = sorted(n for n in os.listdir(base) if os.path.isfile(os.path.join(base, n, "manifest.json")))
    if not machines:
        # The folder may itself be a machine folder
        if os.path.isfile(os.path.join(base, "manifest.json")):
            return os.path.basename(base.rstrip("/")), base
        raise RestoreError(f"No Bushel backups found in {base}")
    if machine_id:
        if machine_id not in machines:
            raise RestoreError(f"No backup for machine '{machine_id}' (found: {', '.join(machines)})")
        return machine_id, os.path.join(base, machine_id)
    here = bc.resolve_machine_id(cfg)
    if here in machines:
        return here, os.path.join(base, here)
    if len(machines) == 1:
        return machines[0], os.path.join(base, machines[0])
    raise RestoreError(f"Several machines in this backup; pick one with --machine ({', '.join(machines)})")


# --------------------------------------------------------------------------
# File helpers
# --------------------------------------------------------------------------
def _same(a, b):
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    if abs(sa.st_mtime - sb.st_mtime) <= bm.MTIME_TOLERANCE:
        return True
    ha, hb = hashlib.sha256(), hashlib.sha256()
    with open(a, "rb") as fa, open(b, "rb") as fb:
        for ca, cb in zip(iter(lambda: fa.read(1 << 20), b""), iter(lambda: fb.read(1 << 20), b"")):
            ha.update(ca)
            hb.update(cb)
    return ha.digest() == hb.digest()


def target_for(rel):
    """Map a backup-relative path back to this Mac."""
    if rel.startswith("_root" + os.sep):
        return os.sep + rel[len("_root" + os.sep):]
    return os.path.join(bc.home_dir(), rel)


def _ensure_private_parents(target):
    home = bc.home_dir()
    rel = os.path.relpath(target, home)
    top = rel.split(os.sep)[0]
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if top in PRIVATE_DIRS:
        p = os.path.join(home, top)
        for dirpath, _, _ in os.walk(p):
            try:
                os.chmod(dirpath, 0o700)
            except OSError:
                pass


def place_file(src, target, mode, dry_run, overwrite, stats, private=False):
    """Copy src → target with the pre-restore safety copy. Updates stats in place."""
    keep = None
    if os.path.lexists(target) and (os.path.islink(target) or not os.path.isdir(target)):
        if os.path.isfile(target) and _same(src, target):
            stats["unchanged"] += 1
            return
        stats["replaced"] += 1
        if dry_run:
            return
        if not overwrite:
            keep = _safety_name(target)
    else:
        stats["created"] += 1
        if dry_run:
            return
    if private:
        _ensure_private_parents(target)
    else:
        os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + bm.PARTIAL_SUFFIX
    if os.path.lexists(tmp):
        os.remove(tmp)
    try:
        os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # private until the final mode is set
        shutil.copyfile(src, tmp)
        os.chmod(tmp, mode)
        st = os.stat(src)
        os.utime(tmp, (st.st_atime, st.st_mtime))
        if keep:
            os.rename(target, keep)  # only once the new copy is complete
        try:
            os.replace(tmp, target)
        except OSError:
            if keep:
                os.rename(keep, target)
            raise
        _set_aside_logs(src, target, overwrite)
    except OSError:
        if os.path.lexists(tmp):
            os.remove(tmp)
        raise


def _set_aside_logs(src, target, overwrite):
    """A replaced database must not be opened with the old one's write-ahead log: that would corrupt it."""
    if not any(os.path.lexists(target + x) for x in bm.SQLITE_SIDECARS) or not bm.is_sqlite(src):
        return
    for x in bm.SQLITE_SIDECARS:
        if os.path.lexists(target + x) and not os.path.lexists(src + x):
            if overwrite:
                os.remove(target + x)
            else:
                os.rename(target + x, _safety_name(target + x))


def _safety_name(target):
    """Where to keep the file being replaced. Never an existing name: an earlier safety copy stays untouched."""
    keep = target + PRE_RESTORE_SUFFIX
    if os.path.lexists(keep):
        keep = f"{keep}-{time.strftime(bm.STAMP_FMT)}"
    base, n = keep, 2
    while os.path.lexists(keep):
        keep, n = f"{base}-{n}", n + 1
    return keep


def _new_stats():
    return {"created": 0, "replaced": 0, "unchanged": 0, "skipped": 0, "errors": 0, "error_samples": [], "notes": []}


def _fail(stats, msg):
    stats["errors"] += 1
    if len(stats["error_samples"]) < 30:
        stats["error_samples"].append(msg)


class LibraryRestore:
    """Restore Photos libraries beside any existing one: mixing two libraries' files would corrupt both."""

    MARKER = ".bushel-restoring"

    def __init__(self, dry_run, stats):
        self.dry_run, self.stats, self.seen = dry_run, stats, {}

    def map(self, rel):
        """The relative path to restore to, or None when that library was already restored."""
        parts = rel.split(os.sep)
        i = next((n for n, p in enumerate(parts[:-1]) if p.endswith(bc.PHOTOS_SUFFIX)), None)
        if i is None:
            return rel
        lib = os.path.join(*parts[:i + 1])
        new = lib[:-len(bc.PHOTOS_SUFFIX)] + " (Bushel restore)" + bc.PHOTOS_SUFFIX
        if lib not in self.seen:
            target = target_for(new)
            marker = os.path.join(target, self.MARKER)
            done = os.path.lexists(target) and not os.path.lexists(marker)
            self.seen[lib] = None if done else marker
            if done:
                self.stats["notes"].append(f"already restored, left alone: {new}")
            else:
                self.stats["notes"].append(f"Photos library → {new}. To open it, hold Option while starting Photos. "
                                           "Remove it when you no longer need it.")
                if not self.dry_run:
                    os.makedirs(target, exist_ok=True)
                    open(marker, "w").close()
        if self.seen[lib] is None:
            self.stats["skipped"] += 1
            return None
        return os.path.join(new, *parts[i + 1:])

    def finish(self, failed):
        if self.dry_run or failed:
            return  # the marker stays, so running the restore again resumes
        for marker in self.seen.values():
            if marker and os.path.lexists(marker):
                os.remove(marker)


def mode_for(cat, meta, rel):
    """The permissions a file of this category is restored with."""
    try:
        return int(meta["modes"][rel], 8) & 0o777 | 0o400  # always readable by its owner
    except (KeyError, TypeError, ValueError):
        pass
    if cat == "shell_history":
        return 0o600  # backups made before permissions were recorded
    return 0o755 if rel in meta["executables"] else 0o644


def restore_tree(cat_dir, dry_run=False, overwrite=False, progress=None, handle_special=None):
    """Restore every file of a category folder (current/<category>)."""
    stats = _new_stats()
    meta = bm.read_meta(cat_dir)
    meta["executables"] = set(meta["executables"])
    cat = os.path.basename(cat_dir.rstrip(os.sep))
    libs = LibraryRestore(dry_run, stats)
    for dirpath, dirnames, filenames in os.walk(cat_dir):
        rel_dir = os.path.relpath(dirpath, cat_dir)
        rel_dir = "" if rel_dir == "." else rel_dir
        for fn in filenames:
            rel = os.path.join(rel_dir, fn) if rel_dir else fn
            if rel == bm.META_FILE or fn in bm.FINDER_FILES or fn.endswith(bm.PARTIAL_SUFFIX):
                continue
            src = os.path.join(dirpath, fn)
            if handle_special and handle_special(rel, src, stats):
                continue
            try:
                mapped = libs.map(rel)
            except OSError as e:
                _fail(stats, f"{rel}: {e}")
                continue
            if mapped is None:
                continue
            target = target_for(mapped)
            if rel.startswith("_root" + os.sep) and not os.access(os.path.dirname(target) or "/", os.W_OK):
                stats["skipped"] += 1
                stats["notes"].append(f"not writable, skipped: {target}")
                continue
            try:
                place_file(src, target, mode_for(cat, meta, rel), dry_run, overwrite, stats)
            except OSError as e:
                _fail(stats, f"{rel}: {e}")
    for rel in meta["empty_dirs"]:
        try:
            mapped = libs.map(rel)
            target = target_for(mapped) if mapped else None
            if target is None or os.path.lexists(target):
                continue
            stats["created_dirs"] = stats.get("created_dirs", 0) + 1
            if not dry_run:
                os.makedirs(target, exist_ok=True)
        except OSError as e:
            _fail(stats, f"folder {rel}: {e}")
    for rel, link in meta["symlinks"].items():
        try:
            mapped = libs.map(rel)
        except OSError as e:
            _fail(stats, f"symlink {rel}: {e}")
            continue
        if mapped is None:
            continue
        target = target_for(mapped)
        if os.path.lexists(target):
            stats["unchanged"] += 1
            continue
        stats["created"] += 1
        if not dry_run:
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.symlink(link, target)
            except OSError as e:
                _fail(stats, f"symlink {rel}: {e}")
    libs.finish(bool(stats["errors"]))
    return stats


# --------------------------------------------------------------------------
# Single files
# --------------------------------------------------------------------------
BROWSE_CATEGORIES = tuple(c for c in ORDER if c != "secrets")  # the bundle is encrypted; restore it as a whole
BROWSE_LIMIT = 2000


def _inside(base, rel):
    """The path of rel inside base. Refuses anything that leads outside, also through a symlink."""
    path = os.path.join(base, rel or "")
    real, root = os.path.realpath(path), os.path.realpath(base)
    if os.path.isabs(rel or "") or ".." in (rel or "").split(os.sep) or not (real + os.sep).startswith(root + os.sep):
        raise RestoreError(f"Not a path inside the backup: {rel}")
    return os.path.normpath(path)


def _category_dir(md, cfg, machine_id, category):
    if category not in BROWSE_CATEGORIES:
        raise RestoreError(f"Files can be picked from: {', '.join(BROWSE_CATEGORIES)}")
    mid, root = _pick_machine(md.base, machine_id, cfg)
    return mid, os.path.join(root, "current", category)


def browse(cfg, source, machine_id=None, category=None, rel=""):
    """One folder of a backup: its subfolders, files and links. Without a category, the categories."""
    with bm.MountedDestination(source, create=False) as md:
        if not category:
            mid, root = _pick_machine(md.base, machine_id, cfg)
            cats = [c for c in BROWSE_CATEGORIES if os.path.isdir(os.path.join(root, "current", c))]
            return {"machine_id": mid, "category": None, "path": "", "truncated": False,
                    "entries": [{"name": c, "path": "", "category": c, "type": "dir"} for c in cats]}
        mid, base = _category_dir(md, cfg, machine_id, category)
        rel = (rel or "").strip(os.sep)
        folder = _inside(base, rel)
        out = []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.name == bm.META_FILE or e.name in bm.FINDER_FILES or e.name.endswith(bm.PARTIAL_SUFFIX):
                        continue
                    sub = os.path.join(rel, e.name) if rel else e.name
                    st = e.stat(follow_symlinks=False)
                    isdir = e.is_dir(follow_symlinks=False)
                    out.append({"name": e.name, "path": sub, "type": "dir" if isdir else "file",
                                "size": None if isdir else st.st_size, "mtime": st.st_mtime})
        except OSError as e:
            raise RestoreError(f"Cannot read {rel or category}: {e.strerror or e}") from e
        for link, to in bm.read_meta(base)["symlinks"].items():
            if os.path.dirname(link) == rel:
                out.append({"name": os.path.basename(link), "path": link, "type": "link", "to": to})
        out.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
        return {"machine_id": mid, "category": category, "path": rel, "truncated": len(out) > BROWSE_LIMIT,
                "entries": out[:BROWSE_LIMIT]}


def restore_paths(cfg, source, category, paths, machine_id=None, to=None, dry_run=False, overwrite=False,
                  progress=None):
    """Restore single files or folders of one category: in place, or copied under the folder ``to``."""
    say = progress or (lambda m: None)
    wanted = [str(p).strip(os.sep) for p in paths if str(p).strip(os.sep)]
    if not wanted:
        raise RestoreError("Nothing selected")
    to = os.path.abspath(bc.expand_home(to)) if to else None
    if not to and category == "inventory":
        raise RestoreError("Inventory files have no place of their own; copy them to a folder")
    if not to and any(part.endswith(bc.PHOTOS_SUFFIX) for p in wanted for part in p.split(os.sep)):
        raise RestoreError("Files can't be put back into a Photos library one by one; copy them to a folder")
    stats = _new_stats()
    with bm.MountedDestination(source, create=False) as md:
        mid, base = _category_dir(md, cfg, machine_id, category)
        meta = bm.read_meta(base)
        meta["executables"] = set(meta["executables"])
        special = None if to or category != "app_configs" else _preferences_handler(dry_run)

        def target(rel):
            return os.path.join(to, rel) if to else target_for(rel)

        def one(rel):
            src = os.path.join(base, rel)
            if special and special(rel, src, stats):
                return
            place_file(src, target(rel), mode_for(category, meta, rel), dry_run, overwrite, stats)

        def guarded(rel, fn):
            say(f"  {rel} → {target(rel)}")
            try:
                fn()
            except OSError as e:
                _fail(stats, f"{rel}: {e}")

        def link(rel):
            if os.path.lexists(target(rel)):
                stats["unchanged"] += 1
                return
            stats["created"] += 1
            if not dry_run:
                os.makedirs(os.path.dirname(target(rel)), exist_ok=True)
                os.symlink(meta["symlinks"][rel], target(rel))

        for rel in wanted:
            path = _inside(base, rel)
            rel = os.path.relpath(path, base)
            found = rel in meta["symlinks"] or os.path.isfile(path)
            if os.path.isfile(path):
                guarded(rel, lambda r=rel: one(r))
            elif os.path.isdir(path):
                found = True
                for dirpath, dirnames, files in os.walk(path):
                    if not to:
                        dirnames[:] = [d for d in dirnames if not d.endswith(bc.PHOTOS_SUFFIX)]
                    for fn in sorted(files):
                        r = os.path.relpath(os.path.join(dirpath, fn), base)
                        if r == bm.META_FILE or fn in bm.FINDER_FILES or fn.endswith(bm.PARTIAL_SUFFIX):
                            continue
                        guarded(r, lambda r=r: one(r))
                for d in meta["empty_dirs"]:
                    if bm._under_any(d, [rel]) and not dry_run:
                        guarded(d, lambda d=d: os.makedirs(target(d), exist_ok=True))
            for s in meta["symlinks"]:
                if bm._under_any(s, [rel]):
                    found = True
                    guarded(s, lambda s=s: link(s))
            if not found and not any(bm._under_any(d, [rel]) for d in meta["empty_dirs"]):
                _fail(stats, f"{rel}: not in the backup")
            elif not os.path.lexists(path) and not dry_run:
                for d in meta["empty_dirs"]:
                    if bm._under_any(d, [rel]):
                        guarded(d, lambda d=d: os.makedirs(target(d), exist_ok=True))
    return {"success": not stats["errors"], "dry_run": dry_run, "machine_id": mid, "category": category,
            "to": to, "stats": stats}


def print_paths_human(r):
    s = r["stats"]
    print(f"{'✅' if r['success'] else '❌'} {'Would restore' if r['dry_run'] else 'Restored'}: {s['created']} new, "
          f"{s['replaced']} replaced, {s['unchanged']} unchanged" + (f" in {r['to']}" if r["to"] else ""))
    for x in s["notes"] + s["error_samples"]:
        print(f"   • {x}")


# --------------------------------------------------------------------------
# Steps
# --------------------------------------------------------------------------
def _stream(cmd, timeout=None, env=None):
    """Run a long installer command with its output on stderr (stdout stays clean for --json)."""
    try:
        return subprocess.run(cmd, stdout=sys.stderr, stderr=sys.stderr, timeout=timeout, env=env).returncode
    except FileNotFoundError:
        return 127
    except subprocess.TimeoutExpired:
        return 124


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def restore_settings(src_dir, dry_run, stats, checklist):
    """Bring back Bushel's own settings, unless backups are already configured on this Mac."""
    restore_user_settings(src_dir, dry_run, stats, checklist)
    src = os.path.join(src_dir, bc.CONFIG_FILENAME)
    if not os.path.isfile(src):
        return
    target = bc.get_config_path()
    try:
        configured = bool(os.path.exists(target) and bc.load_config(create=False)["destinations"])
    except bc.ConfigError:
        configured = True  # unreadable: leave it for the user
    if configured and not _same(src, target):
        target += ".from-backup"
        checklist.append(f"This Mac already has backup settings; the old Mac's are in {target}")
    try:
        place_file(src, target, 0o600, dry_run, False, stats)
        excludes = os.path.join(src_dir, bc.EXCLUDES_FILENAME)
        if not configured and os.path.isfile(excludes):
            place_file(excludes, bc.get_excludes_path(), 0o644, dry_run, False, stats)
    except OSError as e:
        _fail(stats, f"Bushel settings: {e}")
        return
    stats["notes"].append("Bushel's backup settings (the schedule is not turned on)")


def restore_user_settings(src_dir, dry_run, stats, checklist):
    """Add the old Mac's settings.yml values (schedule, channel, updates) that this Mac doesn't set yet.

    A value this Mac already has, such as the channel bootstrap just chose, is kept and listed.
    """
    import user_settings

    src = os.path.join(src_dir, bm.USER_SETTINGS_FILENAME)
    if not os.path.isfile(src):
        return
    try:
        old = user_settings.parse(_read(src))
        here = user_settings.user_values()
        add = {k: v for k, v in old.items() if k not in here}
        differ = sorted(k for k, v in old.items() if k in here and here[k] != v)
        if add and not dry_run:
            user_settings.save(add)
    except (OSError, user_settings.SettingsError) as e:
        _fail(stats, f"Bushel settings.yml: {e}")
        return
    if add:
        stats["notes"].append(f"Bushel settings{' (would add)' if dry_run else ''}: {', '.join(sorted(add))}")
    if differ:
        checklist.append(f"Kept this Mac's Bushel settings for {', '.join(differ)}; the old Mac's are in {src} "
                         f"(change with bushel schedule / bushel channel)")


def restore_inventory(inv_dir, dry_run, install_software, say, checklist):
    with bm.tool_path():
        return _restore_inventory(inv_dir, dry_run, install_software, say, checklist)


def _wanted(path):
    return [ln.strip() for ln in _read(path).splitlines() if ln.strip()]


def _install_each(kind, wanted, command, tool, go, stats, say, timeout=900):
    """Install a list one by one with `command(item)`; what can't be installed now is listed as a note."""
    if not wanted:
        return
    if not (go and shutil.which(tool)):
        why = "" if go else "to install: "
        stats["notes"].append(f"{kind}: {why}{', '.join(wanted)}" + (f" ({tool} is not installed yet)" if go else ""))
        return
    say(f"📦 {kind}: {len(wanted)} item(s)…")
    failed = []
    for item in wanted:
        if bm._run(command(item), timeout=timeout)[0] == 0:
            stats["installed"].append(f"{kind}:{item}")
        else:
            failed.append(item)
    if failed:
        stats["notes"].append(f"{kind}: could not install {', '.join(failed)}")


def _install_brewfile(brewfile, dry_run, stats, say):
    """brew bundle, except the casks that need a password. Returns the casks left for the software script."""
    casks = rs.brewfile_casks(_read(brewfile))
    missing = rs.missing_casks(casks) if casks else []
    ask = rs.casks_needing_password(missing or [])
    if dry_run:
        return ask
    say("📦 Installing software from the Brewfile (brew bundle)… this can take a while.")
    # sudo can't ask in the GUI, and its prompt is easily missed in brew bundle's output
    skip = " ".join(filter(None, [os.environ.get("HOMEBREW_BUNDLE_CASK_SKIP"), *ask]))
    brc = _stream(["brew", "bundle", "install", "--no-upgrade", "--file", brewfile],
                  env=dict(os.environ, HOMEBREW_BUNDLE_CASK_SKIP=skip) if skip else None)
    if brc == 0:
        stats["installed"].append("Brewfile")
    else:
        _fail(stats, "brew bundle install reported errors (App Store items need you signed in to the App Store)")
    left = rs.missing_casks(casks) if casks else []
    return ask if left is None else left


def restore_macos_settings(inv_dir, dry_run, stats, checklist):
    """Write the recorded preferences. Returns the text of the script for the rest, or None."""
    data = ms.load(os.path.join(inv_dir, ms.FILENAME))
    stats["macos_settings"], stats["macos_script"] = [], []
    if data is None:
        stats["notes"].insert(0, "no macOS settings (Dock, screen timeouts, default browser) in this backup; Bushel "
                                 "records them since 1.3.0")
    elif not shutil.which("defaults") or not real_home():
        stats["notes"].append("macOS settings: skipped (HOME is not the login home)")
        return None
    else:
        r = ms.apply_defaults(data, dry_run, get_default_state_dir())
        stats["macos_settings"] = r["changed"]
        for label in r["failed"]:
            _fail(stats, f"macOS settings: {label} could not be set")
        if r["saved"]:
            stats["notes"].append(f"macOS settings this Mac had before: {r['saved']}")
        if ms.TERMINAL in r["domains"]:
            checklist.append("Quit Terminal (⌘Q) and open it again, for its restored profile and font")
        if r["changed"]:
            checklist.append("Log out and in again, so all macOS settings apply")
    power = ms.power_changes(data) if data else []
    apps = {k: str(v) for k, v in ((data or {}).get("default_apps") or {}).items() if k in ms.SCHEMES}
    font = None
    if not ms.has_terminal_profiles(data):  # an older backup: at least give the prompt the font it needs
        dot = os.path.join(os.path.dirname(inv_dir.rstrip(os.sep)), "dotfiles")
        if os.path.isfile(os.path.join(dot, ".p10k.zsh")) or "powerlevel1" in _read(os.path.join(dot, ".zshrc")):
            font = "MesloLGS-NF-Regular"
    names = {"-b": "on battery", "-c": "on power adapter"}
    stats["macos_script"] = ([f"{key} {value} {names[source]}" for source, key, value in power]
                             + [f"default app for {scheme}: {app}" for scheme, app in sorted(apps.items())]
                             + (["Terminal font: MesloLGS NF"] if font else []))
    return rs.settings_script(power, apps, font)


def _restore_inventory(inv_dir, dry_run, install_software, say, checklist):
    stats = _new_stats()
    casks = []
    stats["installed"] = []
    brewfile = os.path.join(inv_dir, "Brewfile")
    if os.path.isfile(brewfile) and shutil.which("brew"):
        rc, out, _ = bm._run(["brew", "bundle", "check", "--verbose", "--no-upgrade", "--file", brewfile], timeout=600)
        missing = [ln.strip() for ln in out.splitlines() if "needs to be installed" in ln or "is not installed" in ln]
        stats["missing"] = missing
        stats["notes"].append("Brewfile satisfied" if rc == 0 else f"{len(missing) or 'some'} Brewfile item(s) missing")
        if rc != 0 and install_software:
            casks = _install_brewfile(brewfile, dry_run, stats, say)
    elif os.path.isfile(brewfile):
        _fail(stats, "Homebrew not installed: run `bushel setup` first")

    go = install_software and not dry_run
    inv = lambda name: os.path.join(inv_dir, name)  # noqa: E731
    for tool, name, label in (("code", "vscode-extensions.txt", "VS Code"),
                              ("code-insiders", "vscode-insiders-extensions.txt", "VS Code Insiders")):
        want = [w.split("@")[0] for w in _wanted(inv(name))]
        if not want or (tool == "code" and "vscode " in _read(brewfile)):
            continue
        have = set()
        if shutil.which(tool):
            have = set(bm._run([tool, "--list-extensions"], timeout=120)[1].lower().split())
        _install_each(f"{label} extensions", [w for w in want if w.lower() not in have],
                      lambda x, t=tool: [t, "--install-extension", x], tool, go, stats, say, 300)

    _install_each("pipx", [w.split()[0] for w in _wanted(inv("pipx.txt")) if not w.startswith("package ")],
                  lambda x: ["pipx", "install", x], "pipx", go, stats, say)
    _install_each("uv tools", [w.split()[0] for w in _wanted(inv("uv-tools.txt")) if not w.startswith("-")],
                  lambda x: ["uv", "tool", "install", x], "uv", go, stats, say)
    _install_each("rustup toolchains", [w.split()[0] for w in _wanted(inv("rustup-toolchains.txt"))
                                        if "no installed toolchains" not in w],
                  lambda x: ["rustup", "toolchain", "install", x], "rustup", go, stats, say)
    # unindented lines are "name v1.2.3:"; a path in brackets means it was built from a local folder
    crates = [ln.split()[0] for ln in _read(inv("cargo-installs.txt")).splitlines()
              if ln.strip() and not ln[0].isspace() and "(" not in ln]
    _install_each("cargo", crates, lambda x: ["cargo", "install", x], "cargo", go, stats, say, 3600)
    _install_each("Go tools", _wanted(inv("go-tools.txt")), lambda x: ["go", "install", x], "go", go, stats, say)
    # nvm and sdk are shell functions, so a script the user runs installs these
    node = [w for w in _wanted(inv("nvm-node.txt"))
            if not os.path.isdir(os.path.join(bc.home_dir(), ".nvm/versions/node", w))]
    sdkman = [w for w in _wanted(inv("sdkman.txt"))
              if not os.path.isdir(os.path.join(bc.home_dir(), ".sdkman/candidates", *w.split()))]

    npmg = os.path.join(inv_dir, "npm-global.json")
    if os.path.isfile(npmg):
        try:
            deps = [d for d in json.loads(_read(npmg)).get("dependencies", {}) if d not in ("npm", "corepack")]
        except ValueError:
            deps = []
        if deps and go and shutil.which("npm"):
            if bm._run(["npm", "install", "-g", *deps], timeout=900)[0] == 0:
                stats["installed"].append(f"npm:{','.join(deps)}")
            else:
                stats["notes"].append(f"npm -g: could not install {', '.join(deps)}")
        elif deps:
            stats["notes"].append(f"npm -g: {', '.join(deps)}")

    restore_settings(os.path.join(inv_dir, bm.SETTINGS_DIR), dry_run, stats, checklist)
    settings_text = restore_macos_settings(inv_dir, dry_run, stats, checklist)

    agents = []
    la_dir = os.path.join(inv_dir, "LaunchAgents")
    if os.path.isdir(la_dir):
        dst_dir = os.path.expanduser("~/Library/LaunchAgents")
        for fn in sorted(os.listdir(la_dir)):
            src, target = os.path.join(la_dir, fn), os.path.join(dst_dir, fn)
            if not fn.endswith(".plist"):
                continue
            if os.path.exists(target):
                if filecmp.cmp(src, target, shallow=False):  # restored earlier, maybe not loaded yet
                    agents.append((target, *rs.agent_info(src)))
                continue
            agents.append((target, *rs.agent_info(src)))
            if not dry_run:
                os.makedirs(dst_dir, exist_ok=True)
                shutil.copyfile(src, target)
            stats["created"] += 1

    crontab = None
    if os.path.isfile(inv("crontab.txt")):
        # the backup is unmounted after the restore, so the script must name a file on this Mac
        crontab = os.path.join(get_default_state_dir(), "restored-crontab.txt")
        if not dry_run:
            try:
                os.makedirs(os.path.dirname(crontab), exist_ok=True)
                shutil.copyfile(inv("crontab.txt"), crontab)
            except OSError as e:
                _fail(stats, f"crontab: {e}")
                crontab = None

    try:
        apps = json.loads(_read(os.path.join(inv_dir, "applications.json"))).get("manual", [])
    except ValueError:
        apps = []
    missing_apps = [a for a in apps if not any(os.path.exists(os.path.join(d, a["name"] + ".app"))
                                               for d in ("/Applications", os.path.expanduser("~/Applications")))]
    catalog = None
    if missing_apps:
        say(f"🔎 Looking up {len(missing_apps)} manually installed app(s) in Homebrew…")
        catalog = rs.cask_catalog()
        if catalog is None:
            stats["notes"].append("Homebrew's app list could not be downloaded, so apps were not looked up; "
                                  "run the restore again when online")
    brew_apps, hand_apps = rs.match_apps(missing_apps, catalog)
    brew_apps = [a for a in brew_apps if a["cask"] not in {c.rsplit("/", 1)[-1] for c in casks}]
    stats["password_casks"] = casks
    stats["manual_apps"] = [a["name"] for a in missing_apps]
    stats["homebrew_searched"] = catalog is not None
    stats["homebrew_apps"], stats["reinstall_by_hand"] = brew_apps, hand_apps
    stats["node_versions"], stats["sdkman_versions"] = node, sdkman
    stats["background_jobs"] = [label for _, label, _, _ in agents] + (["crontab"] if crontab else [])

    stats["scripts"] = {}
    for kind, name, text, todo in (
            ("software", rs.SOFTWARE_SCRIPT, rs.software_script(brew_apps, node, sdkman, casks),
             "Install the software listed above (asks for your Mac password)"),
            ("macos_settings", rs.SETTINGS_SCRIPT, settings_text,
             "Set screen timeouts, default apps and the like, as listed above"),
            ("background_jobs", rs.JOBS_SCRIPT, rs.jobs_script(agents, crontab),
             "Turn on LaunchAgents and the crontab (asks before each one)")):
        if not text:
            continue
        path = os.path.join(get_default_state_dir(), name)
        if not dry_run:
            try:
                rs.save(path, text)
            except OSError as e:
                _fail(stats, f"{name}: {e}")
                continue
        stats["scripts"][kind] = path
        checklist.append(f"{todo}: bash {shlex.quote(path)}" + (" (the restore creates it)" if dry_run else ""))
    if hand_apps:
        checklist.append(f"Reinstall {len(hand_apps)} app(s) by hand (listed above)")
    return stats


def real_home():
    """True when HOME is the login user's real home (not a sandbox override)."""
    import pwd
    try:
        return os.path.realpath(bc.home_dir()) == os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        return False


def _preferences_handler(dry_run):
    def handle(rel, src, stats):
        if not rel.startswith("_preferences" + os.sep):
            return False
        dom = os.path.basename(rel)[:-len(".plist")]
        if not bm._plist_has_keys(src):
            stats["skipped"] += 1
            return True
        if not real_home():
            # cfprefsd writes to the *real* user domain even when HOME is overridden (sandbox tests)
            stats["skipped"] += 1
            stats["notes"].append(f"preferences {dom}: skipped (HOME is not the login home)")
            return True
        stats["notes"].append(f"preferences: {dom}")
        stats["created"] += 1
        if not dry_run:
            if bm._run(["defaults", "import", dom, src], timeout=30)[0] != 0:
                _fail(stats, f"defaults import {dom} failed")
        return True
    return handle


def _later(source):
    """The command that restores the secrets on their own."""
    where = source.get("name")
    if where in (None, "source"):  # not a configured destination
        where = re.sub(r"^(smb://[^:@/]*):.*@", r"\1@", source.get("url") or source.get("path") or "")
    return f"Restore the secrets (SSH keys, credentials): bushel restore --from {shlex.quote(where)} --category secrets"


def restore_secrets(secrets_dir, passphrase, dry_run, overwrite, say, checklist, cfg, later, ask_passphrase=None):
    stats = _new_stats()
    bundles = bm.list_secret_bundles(secrets_dir)
    if not bundles:
        stats["notes"].append("no secrets bundle in this backup")
        return stats
    bundle = os.path.join(secrets_dir, bundles[-1])
    stats["bundle"] = bundles[-1]
    if dry_run:
        stats["notes"].append(f"would decrypt {bundles[-1]}")
        return stats
    if not passphrase:
        stats["skipped"] += 1
        stats["notes"].append("skipped: no passphrase given")
        checklist.append(later)
        return stats
    listed = None
    for attempt in range(3):
        say(f"🔐 Decrypting {bundles[-1]}…")
        try:
            with bm.open_secrets_image(bundle, passphrase) as mp:
                listed = _place_secrets(mp, overwrite, stats)
            break
        except bm.BackupError as e:
            say(f"⚠️  {bundles[-1]}: {e}")
            again = ask_passphrase() if ask_passphrase and attempt < 2 else None
            if not again:
                checklist.append(later)
                raise RestoreError(f"Could not open the secrets bundle: {e}. Nothing in it was restored, "
                                   "SSH keys included") from e
            passphrase = again
    ssh = sorted(rel for rel in listed if rel.startswith(".ssh" + os.sep))
    if ssh:
        stats["notes"].append(f"~/.ssh: {', '.join(os.path.relpath(r, '.ssh') for r in ssh[:12])}"
                              + (f" and {len(ssh) - 12} more" if len(ssh) > 12 else ""))
    else:
        older = f". Older bundles are in {secrets_dir}" if len(bundles) > 1 else ""
        stats["notes"].append(f"this bundle has no files from ~/.ssh{older}")
    svc = cfg["secrets"]["keychain_service"]
    if real_home() and not bm.has_passphrase(svc):
        try:
            bm.set_passphrase(svc, passphrase)
            stats["notes"].append("passphrase saved to this Mac's Keychain")
        except bm.BackupError:
            pass
    if os.path.isdir(os.path.expanduser("~/.gnupg")):
        bm._run(["gpgconf", "--kill", "gpg-agent"], timeout=15)
    keys = glob_ssh_keys()
    if keys:
        checklist.append("Add SSH keys to the agent/Keychain: ssh-add --apple-use-keychain "
                         + " ".join("~/.ssh/" + shlex.quote(k) for k in keys))
    return stats


def _place_secrets(mp, overwrite, stats):
    """Copy the files of a mounted bundle into place. Returns their home-relative paths."""
    try:
        files = json.loads(_read(os.path.join(mp, "secrets-index.json")))["files"]
    except (ValueError, KeyError, TypeError) as e:
        raise RestoreError("The secrets bundle has no readable index; copy the files by hand "
                           "(docs/RESTORE.md, The secrets bundle by hand)") from e
    placed = []
    for item in files:
        rel = item["path"]
        src = os.path.join(mp, "home", rel)
        if not os.path.isfile(src):
            _fail(stats, f"{rel}: missing from the bundle")
            continue
        try:
            mode = int(item.get("mode", "0o600"), 8)
        except (TypeError, ValueError):
            mode = 0o600
        try:
            place_file(src, target_for(rel), stat.S_IMODE(mode), False, overwrite, stats, private=True)
            placed.append(rel)
        except OSError as e:
            _fail(stats, f"{rel}: {e}")
    return placed


def glob_ssh_keys():
    d = os.path.expanduser("~/.ssh")
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.startswith("id_") and not f.endswith(".pub")
                  and PRE_RESTORE_SUFFIX not in f)


def signing_steps(say):
    """Checklist lines for a GPG key that came back without git or GitHub set up to use it."""
    say("🔏 Checking git commit signing…")
    try:
        return git_signing.checklist(git_signing.check())
    except Exception as e:  # a restore must not fail over advice
        return [f"Git signing could not be checked ({e}); run bushel doctor --quick"]


DEFAULT_CHECKLIST = [
    "Sign in: App Store, iCloud, and your apps (browsers, chat, VPN, Office/OneDrive, AI tools)",
    "VPN: Mullvad needs your account number; OpenVPN passwords are not in the backup",
    "GitHub CLI: gh auth status (gh auth login if needed)",
    "Workspaces: git fetch --all in active repos and check `git status`",
    "When the restore is complete, turn on backups for this Mac: bushel backup setup",
]


def restore(cfg, source, machine_id=None, categories=None, dry_run=False, passphrase=None, skip_secrets=False,
            install_software=True, overwrite=False, progress=None, ask_passphrase=None):
    say = progress or (lambda m: None)
    checklist, warnings = [], []
    result = {"started_at": bm.now_iso(), "dry_run": dry_run, "source": source.get("url") or source.get("path"),
              "steps": {}, "success": True, "warnings": warnings}
    with bm.MountedDestination(source, create=False) as md:
        mid, root = _pick_machine(md.base, machine_id, cfg)
        result["machine_id"] = mid
        try:
            result["manifest"] = json.loads(_read(os.path.join(root, "manifest.json")))
        except ValueError:
            result["manifest"] = {}
        current = os.path.join(root, "current")
        available = [c for c in ORDER if os.path.isdir(os.path.join(current, c))]
        if bm.list_secret_bundles(os.path.join(root, "secrets")):
            available.append("secrets")
        cats = [c for c in ORDER if c in available and (not categories or c in categories)]
        if categories:
            bad = [c for c in categories if c not in bc.CATEGORY_IDS]
            if bad:
                raise bc.ConfigError(f"Unknown category: {', '.join(bad)}")
        if "secrets" not in available and not skip_secrets and (not categories or "secrets" in categories):
            warnings.append("This backup has no encrypted secrets bundle, so SSH keys, credentials and .env files "
                            "can't be restored from it.")
        if skip_secrets and "secrets" in cats:
            cats.remove("secrets")
            result["steps"]["secrets"] = dict(_new_stats(), notes=["skipped"], not_restored=True)
            if not dry_run:
                warnings.append(SECRETS_MISSING)
            checklist.append(_later(source))
        result["categories"] = cats
        for cat in cats:
            say(f"→ Restoring {bc.CATEGORY_LABELS.get(cat, cat)}…")
            try:
                if cat == "inventory":
                    st = restore_inventory(os.path.join(current, cat), dry_run, install_software, say, checklist)
                elif cat == "secrets":
                    st = restore_secrets(os.path.join(root, "secrets"), passphrase, dry_run, overwrite, say,
                                         checklist, cfg, _later(source), ask_passphrase)
                else:
                    st = restore_tree(os.path.join(current, cat), dry_run=dry_run, overwrite=overwrite, progress=say,
                                      handle_special=_preferences_handler(dry_run) if cat == "app_configs" else None)
            except RestoreError as e:
                if cat == "secrets":
                    warnings.append(SECRETS_MISSING)
                st = dict(_new_stats(), errors=1, error_samples=[str(e)])
            result["steps"][cat] = st
            if st.get("errors"):
                result["success"] = False
    if not dry_run and {"secrets", "dotfiles"} & set(cats):
        checklist.extend(signing_steps(say))
    if any(s.get("replaced") for s in result["steps"].values()) and not overwrite:
        checklist.append(f"Existing files that differed were kept as *{PRE_RESTORE_SUFFIX}*; review & delete them")
    result["checklist"] = checklist + DEFAULT_CHECKLIST
    result["finished_at"] = bm.now_iso()
    if not dry_run:
        try:
            os.makedirs(get_default_state_dir(), exist_ok=True)
            with open(os.path.join(get_default_state_dir(), "restore.json"), "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2, default=str)
        except OSError:
            pass
    return result


def _print_software(st, dry_run):
    """What the generated scripts cover, and what no script can reinstall."""
    lines = [f"{a['name']} → {a['cask']}" + (f"  ({a['description']})" if a["description"] else "")
             for a in st.get("homebrew_apps", [])]
    lines = [f"{c} (from the Brewfile)" for c in st.get("password_casks", [])] + lines
    lines += [f"Node {v} (nvm)" for v in st.get("node_versions", [])]
    lines += [f"{v} (SDKMAN)" for v in st.get("sdkman_versions", [])]
    for title, items in ((f"🖥  macOS settings {'to set' if dry_run else 'set'}:", st.get("macos_settings", [])),
                         (f"📦 {'Would go' if dry_run else 'Put'} into the software script:", lines),
                         ("🖥  macOS settings that need your password or approval, in a script of their own:",
                          st.get("macos_script", [])),
                         ("⚙️  Background jobs, in a script of their own:", st.get("background_jobs", []))):
        if items:
            print("-" * 78)
            print(title)
            for x in items:
                print(f"   • {x}")
    if st.get("reinstall_by_hand"):
        print("-" * 78)
        why = "no clear match in Homebrew" if st.get("homebrew_searched") else "Homebrew was not searched"
        print(f"✋ Reinstall by hand ({why}):")
        for a in st["reinstall_by_hand"]:
            maybe = f"  (maybe: {', '.join(a['maybe'])})" if a["maybe"] else ""
            print(f"   • {a['name']} {a['version']}".rstrip() + maybe)
        if any(a["maybe"] for a in st["reinstall_by_hand"]):
            print("   If a suggestion is the right app: brew install --cask <suggestion>")


def print_human(r):
    print("=" * 78)
    print(f"♻️  Restore {'plan (dry run) ' if r['dry_run'] else ''}from {r['source']} — machine '{r.get('machine_id')}'")
    print("=" * 78)
    for w in r.get("warnings", []):
        print(f"⚠️  {w}")
    for cat, st in r["steps"].items():
        badge = "⚠️ " if st.get("errors") else "⏭ " if st.get("not_restored") else "✅"
        print(f"{badge} {cat:<14} new {st.get('created', 0):>6}  replaced {st.get('replaced', 0):>5}  "
              f"unchanged {st.get('unchanged', 0):>6}  errors {st.get('errors', 0)}")
        for n in st.get("notes", [])[:8]:
            print(f"      {n}")
        for m in st.get("missing", [])[:15]:
            print(f"      missing: {m}")
        for e in st.get("error_samples", [])[:5]:
            print(f"      error: {e}")
    _print_software(r["steps"].get("inventory", {}), r["dry_run"])
    print("-" * 78)
    print("📋 Next steps:")
    for c in r.get("checklist", []):
        print(f"   ☐ {c}")
    print("=" * 78)


def offer_scripts(r, ask_yes):
    """At a terminal, run the scripts this restore wrote, each only after a yes."""
    if r["dry_run"]:
        return
    scripts = r["steps"].get("inventory", {}).get("scripts", {})
    for kind, what in (("software", "Install the remaining software now? It asks for your Mac password"),
                       ("macos_settings", "Set the remaining macOS settings now?"),
                       ("background_jobs", "Review the background jobs now? It asks before each one")):
        path = scripts.get(kind)
        if path and os.path.isfile(path) and ask_yes(what):
            subprocess.run(["/bin/bash", path])
