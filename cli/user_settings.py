#!/usr/bin/env python3
"""
User settings, kept apart from the release's own defaults.

``group_vars/all.yml`` ships with every release and is tracked by git, so Bushel never
writes to it: an edited copy makes the checkout dirty and blocks updates. What the user
changes (through the CLI, TUI, GUI or by hand) lives in ``settings.yml``, which is read
after ``all.yml`` and wins:

  installed channel   ~/.config/bushel/settings.yml
  local checkout      <checkout>/.bushel/settings.yml
  $BUSHEL_SETTINGS_FILE overrides both

Only top-level scalars and flat lists of scalars are supported, which is all
``all.yml`` uses. Standard library only: bootstrap runs this before anything is installed.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)
WORKSPACE_DIR = os.path.dirname(CLI_DIR)

SETTINGS_ENV = "BUSHEL_SETTINGS_FILE"
DEFAULTS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")
TRACKED_REL = os.path.join("group_vars", "all.yml")

HEADER = """---
# Your Bushel settings. These override group_vars/all.yml, which is replaced by updates.
"""

# Where updates come from follows the release. Older installs carry addresses that never worked, and
# copying them would keep updates broken. Anyone who wants another address can still set it here by hand.
NOT_MIGRATED = ("channels_manifest_url", "github_repo_url")

_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(?:[ \t]+(.*))?$")


class SettingsError(RuntimeError):
    pass


def settings_path(workspace_dir=None):
    """The file user settings are read from and written to."""
    override = os.environ.get(SETTINGS_ENV)
    if override:
        return os.path.expanduser(override)
    from state_manager import get_bushel_env

    if get_bushel_env(workspace_dir) == "global":
        import backup_config as bc

        return os.path.join(bc.get_config_dir(), "settings.yml")
    return os.path.join(workspace_dir or WORKSPACE_DIR, ".bushel", "settings.yml")


# --------------------------------------------------------------------------
# Flat YAML
# --------------------------------------------------------------------------
def _parse_scalar(raw):
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quote = raw[0]
        end = raw.find(quote, 1)
        if end != -1:
            return raw[1:end]
    raw = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    low = raw.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    return raw


def parse(text):
    """Parse top-level scalars and flat lists. Anything else is ignored."""
    values, list_key = {}, None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped == "---":
            continue
        if list_key and stripped.startswith("- "):
            values[list_key].append(_parse_scalar(stripped[2:]))
            continue
        list_key = None
        m = _KEY_RE.match(line.rstrip())
        if not m:
            continue
        key, raw = m.group(1), (m.group(2) or "").strip()
        if not raw or raw.startswith("#"):
            values[key], list_key = [], key
        elif raw.startswith("[]"):
            values[key] = []
        else:
            values[key] = _parse_scalar(raw)
    return values


def _format_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if "\n" in text:
        raise SettingsError("Settings values must be a single line")
    if '"' not in text and "\\" not in text:
        return f'"{text}"'
    return "'" + text.replace("'", "''") + "'"


def _format(key, value):
    if isinstance(value, (list, tuple)):
        if not value:
            return [f"{key}: []"]
        # Plain ids stay unquoted, the way all.yml writes them
        return [f"{key}:"] + [
            f"  - {v}" if isinstance(v, str) and re.fullmatch(r"[A-Za-z][\w.@+-]*", v) else f"  - {_format_scalar(v)}"
            for v in value
        ]
    return [f"{key}: {_format_scalar(value)}"]


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def apply(text, values):
    """Return text with values set; comments and unrelated keys are kept."""
    lines, out, i, done = text.splitlines(), [], 0, set()
    while i < len(lines):
        m = _KEY_RE.match(lines[i].rstrip())
        key = m.group(1) if m else None
        if key not in values:
            out.append(lines[i])
            i += 1
            continue
        raw = (m.group(2) or "").strip()
        comment = ""
        if not isinstance(values[key], (list, tuple)) and raw[:1] not in ("'", '"'):
            c = re.search(r"\s+#.*$", raw)
            comment = c.group(0) if c else ""
        new = _format(key, values[key])
        out.append(new[0] + comment)
        out.extend(new[1:])
        done.add(key)
        i += 1
        if not raw or raw.startswith("#"):  # drop the old list items
            while i < len(lines) and lines[i].strip().startswith("- "):
                i += 1
    for key, value in values.items():
        if key not in done:
            out.extend(_format(key, value))
    return "\n".join(out) + "\n"


def load(vars_file=None):
    """Effective values: the release defaults plus the user's settings.

    With ``vars_file`` only that file is read.
    """
    if vars_file:
        return parse(_read(vars_file))
    values = parse(_read(DEFAULTS_FILE))
    values.update(parse(_read(settings_path())))
    return values


def user_values():
    """Only what the user has overridden."""
    return parse(_read(settings_path()))


def save(values, vars_file=None):
    """Write values to the user's settings (or to ``vars_file``). None values are ignored."""
    values = {k: v for k, v in values.items() if v is not None}
    path = vars_file or settings_path()
    if not values:
        return path
    text = apply(_read(path) or HEADER, values)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    real = os.path.realpath(path)  # keep a symlinked settings file (dotfile managers) a symlink
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real) if os.path.isdir(os.path.dirname(real)) else directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, os.stat(real).st_mode & 0o777 if os.path.exists(real) else 0o644)
        os.replace(tmp, real)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return path


# --------------------------------------------------------------------------
# Migration from an edited group_vars/all.yml
# --------------------------------------------------------------------------
def changed_values(live_text, base_text):
    """Values in live that the user changed from base, minus known-broken addresses."""
    live, base = parse(live_text), parse(base_text)
    out = {}
    for key, value in live.items():
        if key in base and base[key] == value:
            continue
        if key in NOT_MIGRATED:
            continue
        out[key] = value
    return out


def migrate(live_text, base_text):
    """Copy the user's edits into settings.yml. Existing settings win. Returns what was added."""
    have = user_values()
    new = {k: v for k, v in changed_values(live_text, base_text).items() if k not in have}
    if new:
        save(new)
    return new


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=30)


def migrate_checkout(repo):
    """Move edits out of an installed checkout's tracked all.yml and make that file clean again.

    The edited file is kept next to settings.yml, so nothing is lost. Returns
    ``{"moved": {...}, "kept": path}`` or None when there was nothing to do.
    """
    tracked = os.path.join(repo, TRACKED_REL)
    if not os.path.isfile(tracked) or not os.path.isdir(os.path.join(repo, ".git")):
        return None
    if not _git(repo, "status", "--porcelain", "--", TRACKED_REL).stdout.strip():
        return None
    base = _git(repo, "show", f"HEAD:{TRACKED_REL.replace(os.sep, '/')}")
    if base.returncode != 0:
        return None
    moved = migrate(_read(tracked), base.stdout)
    keep = keep_copy(tracked)
    res = _git(repo, "checkout", "HEAD", "--", TRACKED_REL)
    if res.returncode != 0:
        raise SettingsError(f"Could not reset {tracked}: {res.stderr.strip()}")
    return {"moved": moved, "kept": keep}


def keep_copy(path, label="all.yml.before-update"):
    directory = os.path.dirname(settings_path())
    os.makedirs(directory, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest, n = os.path.join(directory, f"{label}-{stamp}"), 1
    while os.path.exists(dest):
        dest, n = os.path.join(directory, f"{label}-{stamp}-{n}"), n + 1
    shutil.copy2(path, dest)
    return dest


def main(argv=None):
    p = argparse.ArgumentParser(description="Bushel settings helper (used by bootstrap)")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate", help="move edits from a saved all.yml into settings.yml")
    m.add_argument("--live", required=True)
    m.add_argument("--base", required=True)
    s = sub.add_parser("set", help="set one value")
    s.add_argument("key")
    s.add_argument("value")
    sub.add_parser("reset", help="set settings.yml aside and use the release defaults")
    args = p.parse_args(argv)
    if args.cmd == "migrate":
        moved = migrate(_read(args.live), _read(args.base))
        if moved:
            print(f"🗂️  Moved your settings to {settings_path()}: {', '.join(sorted(moved))}")
            print(f"   The old file is kept at {keep_copy(args.live)}")
    elif args.cmd == "set":
        save({args.key: _parse_scalar(args.value)})
    elif args.cmd == "reset" and os.path.exists(settings_path()):
        kept = keep_copy(settings_path(), "settings.yml.before-reset")
        os.remove(settings_path())
        print(f"🗂️  Your settings were set aside: {kept}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
