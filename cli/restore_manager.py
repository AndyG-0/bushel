#!/usr/bin/env python3
"""
Restore a Bushel backup onto this Mac (shared by the CLI, TUI and GUI).

Order: inventory (reinstall software) → dotfiles → app configs → shell history
→ secrets (decrypt bundle) → workspaces → personal folders → checklist.

Safety:
* Idempotent: identical files are skipped, so it can be re-run any time.
* Non-destructive: a differing existing file is kept as ``<file>.bushel-pre-restore``
  (unless ``overwrite``).
* ``dry_run`` reads the backup but changes nothing on this Mac.
"""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

import backup_config as bc
import backup_manager as bm
from state_manager import get_default_state_dir

PRE_RESTORE_SUFFIX = ".bushel-pre-restore"
FILE_CATEGORIES = ("dotfiles", "app_configs", "shell_history", "workspaces", "user_data")
ORDER = ("inventory", "dotfiles", "app_configs", "shell_history", "secrets", "workspaces", "user_data")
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
    if os.path.lexists(target) and not os.path.isdir(target):
        if _same(src, target):
            stats["unchanged"] += 1
            return
        stats["replaced"] += 1
        if dry_run:
            return
        if not overwrite:
            keep = target + PRE_RESTORE_SUFFIX
            if not os.path.lexists(keep):
                os.rename(target, keep)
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
    os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))  # private until the final mode is set
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    st = os.stat(src)
    os.utime(tmp, (st.st_atime, st.st_mtime))
    os.replace(tmp, target)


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


def restore_tree(cat_dir, dry_run=False, overwrite=False, progress=None, handle_special=None):
    """Restore every file of a category folder (current/<category>)."""
    stats = _new_stats()
    meta = {}
    try:
        with open(os.path.join(cat_dir, bm.META_FILE), "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        pass
    execs = set(meta.get("executables", []))
    modes = meta.get("modes")
    if not isinstance(modes, dict):
        modes = {}

    def mode_for(rel):
        try:
            mode = int(modes[rel], 8) & 0o777
            return mode | 0o400  # always readable by its owner
        except (KeyError, TypeError, ValueError):
            pass
        if os.path.basename(cat_dir.rstrip(os.sep)) == "shell_history":
            return 0o600  # backups made before permissions were recorded
        return 0o755 if rel in execs else 0o644

    libs = LibraryRestore(dry_run, stats)
    for dirpath, dirnames, filenames in os.walk(cat_dir):
        rel_dir = os.path.relpath(dirpath, cat_dir)
        rel_dir = "" if rel_dir == "." else rel_dir
        for fn in filenames:
            rel = os.path.join(rel_dir, fn) if rel_dir else fn
            if rel == bm.META_FILE or fn.endswith(bm.PARTIAL_SUFFIX):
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
                place_file(src, target, mode_for(rel), dry_run, overwrite, stats)
            except OSError as e:
                _fail(stats, f"{rel}: {e}")
    for rel, link in (meta.get("symlinks") or {}).items():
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
# Steps
# --------------------------------------------------------------------------
def _stream(cmd, timeout=None):
    """Run a long installer command with its output on stderr (stdout stays clean for --json)."""
    try:
        return subprocess.run(cmd, stdout=sys.stderr, stderr=sys.stderr, timeout=timeout).returncode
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


def restore_inventory(inv_dir, dry_run, install_software, say, checklist):
    stats = _new_stats()
    stats["installed"] = []
    brewfile = os.path.join(inv_dir, "Brewfile")
    if os.path.isfile(brewfile) and shutil.which("brew"):
        rc, out, _ = bm._run(["brew", "bundle", "check", "--verbose", "--no-upgrade", "--file", brewfile], timeout=600)
        missing = [ln.strip() for ln in out.splitlines() if "needs to be installed" in ln or "is not installed" in ln]
        stats["missing"] = missing
        stats["notes"].append("Brewfile satisfied" if rc == 0 else f"{len(missing) or 'some'} Brewfile item(s) missing")
        if rc != 0 and install_software and not dry_run:
            say("📦 Installing software from the Brewfile (brew bundle)… this can take a while.")
            brc = _stream(["brew", "bundle", "install", "--no-upgrade", "--file", brewfile])
            if brc == 0:
                stats["installed"].append("Brewfile")
            else:
                _fail(stats, "brew bundle install reported errors (App Store items need you signed in to the App Store)")
    elif os.path.isfile(brewfile):
        _fail(stats, "Homebrew not installed: run `bushel setup` first")

    vsc = os.path.join(inv_dir, "vscode-extensions.txt")
    if os.path.isfile(vsc) and "vscode " not in _read(brewfile) and shutil.which("code"):
        _, have, _ = bm._run(["code", "--list-extensions"], timeout=120)
        have = set(have.lower().split())
        want = [ln.split("@")[0].strip() for ln in _read(vsc).splitlines() if ln.strip()]
        todo = [w for w in want if w.lower() not in have]
        stats["notes"].append(f"VS Code: {len(todo)} extension(s) to install")
        if install_software and not dry_run:
            for ext in todo:
                if bm._run(["code", "--install-extension", ext], timeout=300)[0] == 0:
                    stats["installed"].append(f"vscode:{ext}")

    pipx = os.path.join(inv_dir, "pipx.txt")
    if os.path.isfile(pipx):
        pkgs = [ln.split()[0] for ln in _read(pipx).splitlines() if ln.strip()]
        if install_software and not dry_run and shutil.which("pipx"):
            for p in pkgs:
                if bm._run(["pipx", "install", p], timeout=600)[0] == 0:
                    stats["installed"].append(f"pipx:{p}")
        else:
            stats["notes"].append(f"pipx: {', '.join(pkgs)}")

    uvt = os.path.join(inv_dir, "uv-tools.txt")
    if os.path.isfile(uvt):
        tools = [ln.split()[0] for ln in _read(uvt).splitlines() if ln.strip() and not ln.startswith("-")]
        if install_software and not dry_run and shutil.which("uv"):
            for t in tools:
                if bm._run(["uv", "tool", "install", t], timeout=600)[0] == 0:
                    stats["installed"].append(f"uv:{t}")
        else:
            stats["notes"].append(f"uv tools: {', '.join(tools)}")

    npmg = os.path.join(inv_dir, "npm-global.json")
    if os.path.isfile(npmg):
        try:
            deps = [d for d in json.loads(_read(npmg)).get("dependencies", {}) if d not in ("npm", "corepack")]
        except ValueError:
            deps = []
        if deps and install_software and not dry_run and shutil.which("npm"):
            if bm._run(["npm", "install", "-g", *deps], timeout=900)[0] == 0:
                stats["installed"].append(f"npm:{','.join(deps)}")
        elif deps:
            stats["notes"].append(f"npm -g: {', '.join(deps)}")

    restore_settings(os.path.join(inv_dir, bm.SETTINGS_DIR), dry_run, stats, checklist)

    la_dir = os.path.join(inv_dir, "LaunchAgents")
    if os.path.isdir(la_dir):
        dst_dir = os.path.expanduser("~/Library/LaunchAgents")
        for fn in sorted(os.listdir(la_dir)):
            target = os.path.join(dst_dir, fn)
            if os.path.exists(target):
                continue
            checklist.append(f"Review & load restored LaunchAgent: launchctl bootstrap gui/$(id -u) {target}")
            if not dry_run:
                os.makedirs(dst_dir, exist_ok=True)
                shutil.copyfile(os.path.join(la_dir, fn), target)
            stats["created"] += 1

    if os.path.isfile(os.path.join(inv_dir, "crontab.txt")):
        checklist.append(f"Re-create your crontab if still needed: crontab {os.path.join(inv_dir, 'crontab.txt')}")

    try:
        apps = json.loads(_read(os.path.join(inv_dir, "applications.json"))).get("manual", [])
    except ValueError:
        apps = []
    missing_apps = [a for a in apps if not os.path.exists(os.path.join("/Applications", a["name"] + ".app"))]
    stats["manual_apps"] = [a["name"] for a in missing_apps]
    for a in missing_apps:
        checklist.append(f"Reinstall manually: {a['name']} {a.get('version', '')} (try `brew search --cask \"{a['name']}\"`)")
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


def restore_secrets(secrets_dir, passphrase, dry_run, overwrite, say, checklist, cfg):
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
        checklist.append("Restore secrets later: bushel restore --category secrets")
        return stats
    mp = tempfile.mkdtemp(prefix="bushel-restore-secrets-")
    os.chmod(mp, 0o700)
    say(f"🔐 Decrypting {bundles[-1]}…")
    r = subprocess.run(["hdiutil", "attach", "-stdinpass", "-nobrowse", "-readonly", "-noverify", "-mountpoint", mp,
                        bundle], input=passphrase.encode("utf-8"), capture_output=True, timeout=300)
    if r.returncode != 0:
        os.rmdir(mp)
        raise RestoreError("Could not open the secrets bundle (wrong passphrase?)")
    try:
        try:
            index = json.loads(_read(os.path.join(mp, "secrets-index.json")))
        except ValueError:
            index = {"files": []}
        for item in index.get("files", []):
            rel = item["path"]
            src = os.path.join(mp, "home", rel)
            if not os.path.isfile(src):
                continue
            try:
                mode = int(item.get("mode", "0o600"), 8)
            except (TypeError, ValueError):
                mode = 0o600
            try:
                place_file(src, target_for(rel), stat.S_IMODE(mode), False, overwrite, stats, private=True)
            except OSError as e:
                _fail(stats, f"{rel}: {e}")
    finally:
        subprocess.run(["hdiutil", "detach", "-quiet", mp], capture_output=True, timeout=120)
        try:
            os.rmdir(mp)
        except OSError:
            pass
    svc = cfg["secrets"]["keychain_service"]
    if real_home() and not bm.has_passphrase(svc):
        try:
            bm.set_passphrase(svc, passphrase)
            stats["notes"].append("passphrase saved to this Mac's Keychain")
        except bm.BackupError:
            pass
    if os.path.isdir(os.path.expanduser("~/.gnupg")):
        bm._run(["gpgconf", "--kill", "gpg-agent"], timeout=15)
    if glob_ssh_keys():
        checklist.append("Add SSH keys to the agent/Keychain: ssh-add --apple-use-keychain ~/.ssh/id_ed25519")
    return stats


def glob_ssh_keys():
    d = os.path.expanduser("~/.ssh")
    if not os.path.isdir(d):
        return []
    return [f for f in os.listdir(d) if f.startswith("id_") and not f.endswith(".pub")]


DEFAULT_CHECKLIST = [
    "Sign in: App Store, iCloud, and your apps (browsers, chat, VPN, Office/OneDrive, AI tools)",
    "GitHub CLI: gh auth status (gh auth login if needed)",
    "Workspaces: git fetch --all in active repos and check `git status`",
    "When the restore is complete, turn on backups for this Mac: bushel backup setup",
]


def restore(cfg, source, machine_id=None, categories=None, dry_run=False, passphrase=None, skip_secrets=False,
            install_software=True, overwrite=False, progress=None):
    say = progress or (lambda m: None)
    checklist = []
    result = {"started_at": bm.now_iso(), "dry_run": dry_run, "source": source.get("url") or source.get("path"),
              "steps": {}, "success": True}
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
        if skip_secrets and "secrets" in cats:
            cats.remove("secrets")
            result["steps"]["secrets"] = dict(_new_stats(), notes=["skipped"])
            checklist.append("Restore secrets later: bushel restore --category secrets")
        result["categories"] = cats
        for cat in cats:
            say(f"→ Restoring {bc.CATEGORY_LABELS.get(cat, cat)}…")
            try:
                if cat == "inventory":
                    st = restore_inventory(os.path.join(current, cat), dry_run, install_software, say, checklist)
                elif cat == "secrets":
                    st = restore_secrets(os.path.join(root, "secrets"), passphrase, dry_run, overwrite, say,
                                         checklist, cfg)
                else:
                    st = restore_tree(os.path.join(current, cat), dry_run=dry_run, overwrite=overwrite, progress=say,
                                      handle_special=_preferences_handler(dry_run) if cat == "app_configs" else None)
            except RestoreError as e:
                st = dict(_new_stats(), errors=1, error_samples=[str(e)])
            result["steps"][cat] = st
            if st.get("errors"):
                result["success"] = False
    if any(s.get("replaced") for s in result["steps"].values()) and not overwrite:
        checklist.append(f"Existing files that differed were kept as *{PRE_RESTORE_SUFFIX}; review & delete them")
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


def print_human(r):
    print("=" * 78)
    print(f"♻️  Restore {'plan (dry run) ' if r['dry_run'] else ''}from {r['source']} — machine '{r.get('machine_id')}'")
    print("=" * 78)
    for cat, st in r["steps"].items():
        badge = "✅" if not st.get("errors") else "⚠️ "
        print(f"{badge} {cat:<14} new {st.get('created', 0):>6}  replaced {st.get('replaced', 0):>5}  "
              f"unchanged {st.get('unchanged', 0):>6}  errors {st.get('errors', 0)}")
        for n in st.get("notes", [])[:8]:
            print(f"      {n}")
        for m in st.get("missing", [])[:15]:
            print(f"      missing: {m}")
        for e in st.get("error_samples", [])[:5]:
            print(f"      error: {e}")
    print("-" * 78)
    print("📋 Next steps:")
    for c in r.get("checklist", []):
        print(f"   ☐ {c}")
    print("=" * 78)
