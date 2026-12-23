#!/usr/bin/env python3
"""
What a restore can't do itself, as scripts the user runs (used by restore_manager).

* ``match_apps``       – which manually installed apps Homebrew has as a cask.
* ``software_script``  – installs those, plus Node (nvm) and SDKMAN versions.
* ``jobs_script``      – loads LaunchAgents and the crontab, asking before each one.

The whole cask catalogue is downloaded and searched here, so app names never leave this Mac.
Everything taken from the backup goes into the scripts through ``shlex.quote``.
"""

import json
import os
import plistlib
import re
import shlex

import backup_manager as bm

CATALOG_URL = "https://formulae.brew.sh/api/cask.json"
SOFTWARE_SCRIPT = "restore-software.sh"
JOBS_SCRIPT = "restore-background-jobs.sh"
_IDENTIFIER = re.compile(r"\b(?:com|org|net|io|dev|app|co|us|de)\.[\w-]+\.[\w-]+")


# --------------------------------------------------------------------------
# Finding apps in Homebrew
# --------------------------------------------------------------------------
def cask_catalog():
    """Every Homebrew cask, or None when it can't be downloaded."""
    # curl, not urllib: a python.org Python has no root certificates until they are installed
    rc, out, _ = bm._run(["curl", "-fsSL", "--compressed", "--max-time", "90", CATALOG_URL], timeout=100)
    if rc != 0:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def _plain(name):
    """"Alfred 5" and "alfred" compare equal: old backups name old major versions."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\s+v?\d+(\.\d+)*$", "", name.lower()))


def _bundle_names(cask):
    """Lower-case names of the .app bundles this cask puts on the Mac."""
    names = set()
    for art in cask.get("artifacts") or []:
        if not isinstance(art, dict):
            continue
        if art.get("app"):
            target = art.get("target")
            names.update([target] if isinstance(target, str) else [a for a in art["app"] if isinstance(a, str)])
        for step in art.get("uninstall") or []:  # a .pkg cask only names its app here
            gone = step.get("delete", []) if isinstance(step, dict) else []
            names.update(p for p in ([gone] if isinstance(gone, str) else gone)
                         if re.fullmatch(r"/Applications/[^/]+\.app", p))
    return {os.path.basename(n).lower() for n in names}


def _artifacts_text(cask):
    return json.dumps(cask.get("artifacts") or []).lower()


def _mentions(text, bundle_id):
    return re.search(rf"(?<![\w.-]){re.escape(bundle_id.lower())}(?![\w-])", text) is not None


def _identity(cask, bundle_id):
    """True: the cask mentions this bundle id. False: it only mentions other vendors. None: can't tell."""
    if not bundle_id:
        return None
    text = _artifacts_text(cask)
    if _mentions(text, bundle_id):
        return True
    ids = [i for i in _IDENTIFIER.findall(text) if not i.startswith("com.apple.")]
    vendor = ".".join(bundle_id.lower().split(".")[:2])
    return False if ids and not any(i.startswith(vendor + ".") for i in ids) else None


def match_apps(apps, catalog):
    """Split apps into (from Homebrew, by hand). Only a clear match counts; doubtful ones become suggestions."""
    by_bundle, by_name = {}, {}
    for cask in catalog or []:
        if cask.get("disabled"):
            continue
        for n in _bundle_names(cask):
            by_bundle.setdefault(n, []).append(cask)
        for n in {_plain(x) for x in cask.get("name") or []} - {""}:
            by_name.setdefault(n, []).append(cask)

    brew, hand, texts = [], [], None
    for app in apps:
        entry = {"name": app["name"], "version": app.get("version") or ""}
        same_bundle = by_bundle.get(app["name"].lower() + ".app", [])
        same_name = by_name.get(_plain(app["name"]), [])
        found = same_bundle + [c for c in same_name if c not in same_bundle]
        identity = {c["token"]: _identity(c, app.get("bundle_id")) for c in found}
        sure = [c for c in found if identity[c["token"]]]
        if not sure:  # the same file name is enough, unless the cask is clearly another vendor's app
            sure = [c for c in same_bundle if identity[c["token"]] is None]
        if len(sure) > 1:  # prefer the app itself to a suite with it, and the regular release to foo@beta
            sure = [c for c in sure if c in same_name] or sure
            sure = [c for c in sure if "@" not in c["token"]] or sure
        if len(sure) == 1:
            brew.append(dict(entry, cask=sure[0]["token"], description=sure[0].get("desc") or ""))
        else:
            maybe = [t for t in identity if identity[t] is not False]
            if not maybe and app.get("bundle_id"):  # renamed since: a cask that cleans up after this very app
                texts = texts or [(c["token"], _artifacts_text(c)) for c in catalog or [] if not c.get("disabled")]
                maybe = [t for t, text in texts if _mentions(text, app["bundle_id"])]
            hand.append(dict(entry, maybe=maybe[:3]))
    return brew, hand


# --------------------------------------------------------------------------
# Scripts
# --------------------------------------------------------------------------
_SOFTWARE_HEAD = r'''#!/usr/bin/env bash
# Made by `bushel restore`. Installs what the old Mac had and this one doesn't.
# Safe to run again: what is already installed is skipped, and one failure doesn't stop the rest.
# Homebrew installs the current version of an app, not the one the old Mac had.
# To leave something out, delete its line at the end of this file.

failed=()

for dir in /opt/homebrew/bin /usr/local/bin; do
  if ! command -v brew >/dev/null 2>&1 && [ -x "$dir/brew" ]; then PATH="$dir:$PATH"; fi
done

app() { # cask, app name
  if [ -e "/Applications/$2.app" ] || [ -e "$HOME/Applications/$2.app" ]; then
    printf '✓ %s is already installed\n' "$2"
    return
  fi
  printf '\n📦 %s\n' "$2"
  brew install --cask "$1" || failed+=("$2 (brew install --cask $1)")
}

node() { # version
  if ! command -v nvm >/dev/null 2>&1; then
    export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
    for file in "$NVM_DIR/nvm.sh" /opt/homebrew/opt/nvm/nvm.sh /usr/local/opt/nvm/nvm.sh; do
      if [ -s "$file" ]; then mkdir -p "$NVM_DIR"; . "$file" --no-use; break; fi
    done
  fi
  printf '\n📦 Node %s\n' "$1"
  nvm install "$1" || failed+=("Node $1 (nvm install $1)")
}

sdkman() { # candidate, version
  if ! command -v sdk >/dev/null 2>&1; then
    export SDKMAN_DIR="${SDKMAN_DIR:-$HOME/.sdkman}"
    if [ -s "$SDKMAN_DIR/bin/sdkman-init.sh" ]; then . "$SDKMAN_DIR/bin/sdkman-init.sh"; fi
  fi
  if [ -d "$HOME/.sdkman/candidates/$1/$2" ]; then
    printf '✓ %s %s is already installed\n' "$1" "$2"
    return
  fi
  printf '\n📦 %s %s\n' "$1" "$2"
  sdk install "$1" "$2" || failed+=("$1 $2 (sdk install $1 $2)")
}
'''

_JOBS_HEAD = r'''#!/usr/bin/env bash
# Made by `bushel restore`. Turns the old Mac's background jobs back on.
# It shows each one and asks first. Answer no to anything you don't recognize or no longer need.

failed=()

ask() {
  local answer=""
  printf '%s [y/N] ' "$1"
  read -r answer
  case "$answer" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

agent() { # plist, label, program, what it runs
  if launchctl print "gui/$(id -u)/$2" >/dev/null 2>&1; then
    printf '✓ %s is already loaded\n' "$2"
    return
  fi
  printf '\n⚙️  %s\n   runs: %s\n' "$2" "$4"
  if [ ! -f "$1" ]; then
    printf '   Skipped: %s does not exist.\n' "$1"
    return
  fi
  case "$3" in
    /*) [ -e "$3" ] || printf '   ⚠️  %s is not on this Mac yet, so this would fail.\n' "$3" ;;
  esac
  ask "   Load it?" || return 0
  launchctl bootstrap "gui/$(id -u)" "$1" || failed+=("$2")
}

restore_crontab() { # file
  local current saved
  if [ ! -f "$1" ]; then
    printf '\nSkipped the crontab: %s does not exist.\n' "$1"
    return
  fi
  current="$(crontab -l 2>/dev/null)"
  if [ "$current" = "$(cat "$1")" ]; then
    printf '✓ The crontab is already in place\n'
    return
  fi
  printf '\n⏰ Crontab of the old Mac:\n'
  sed 's/^/   /' "$1"
  if [ -n "$current" ]; then printf '   ⚠️  This replaces the crontab this Mac has now (a copy is kept).\n'; fi
  ask "   Use it?" || return 0
  if [ -n "$current" ]; then
    saved="$1.replaced-$(date +%Y%m%d-%H%M%S)"
    if ! printf '%s\n' "$current" >"$saved"; then failed+=("crontab"); return; fi
    printf '   The current one was saved as %s\n' "$saved"
  fi
  crontab "$1" || failed+=("crontab")
}
'''

_TAIL = r'''
if [ "${#failed[@]}" -gt 0 ]; then
  printf '\n⚠️  These did not work:\n'
  printf '   • %s\n' "${failed[@]}"
  exit 1
fi
printf '\n✅ Done.\n'
'''


def _calls(rows):
    # one call per line, so a line break in a name can't split a call
    return "".join(" ".join([fn] + [shlex.quote(re.sub(r"[\x00-\x1f\x7f]", " ", a)) for a in args]) + "\n"
                   for fn, *args in rows)


def software_script(brew_apps, node, sdkman):
    """The script's text, or None when there is nothing to install."""
    rows = [("app", a["cask"], a["name"]) for a in brew_apps]
    rows += [("node", v) for v in node]
    rows += [("sdkman", *v.split()) for v in sdkman if len(v.split()) == 2]
    return f"{_SOFTWARE_HEAD}\n{_calls(rows)}{_TAIL}" if rows else None


def agent_info(path):
    """(label, program, command line) of a LaunchAgent, for the review before loading it."""
    label = os.path.basename(path)[:-len(".plist")]
    try:
        with open(path, "rb") as f:
            pl = plistlib.load(f)
        args = [str(a) for a in pl.get("ProgramArguments") or []]
        program = str(pl.get("Program") or (args[0] if args else ""))
        return str(pl.get("Label") or label), program, shlex.join(args or [program])
    except Exception:  # plistlib raises many kinds for a damaged file
        return label, "", "(unreadable)"


def jobs_script(agents, crontab):
    """agents: [(plist on this Mac, label, program, command line)]; crontab: file on this Mac or None."""
    rows = [("agent", *a) for a in agents]
    if crontab:
        rows.append(("restore_crontab", crontab))
    return f"{_JOBS_HEAD}\n{_calls(rows)}{_TAIL}" if rows else None


def save(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o700)
