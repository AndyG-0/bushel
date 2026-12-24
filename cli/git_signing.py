#!/usr/bin/env python3
"""
Git commit signing with GPG: is it set up, and what to run if it isn't.

Restore copies ~/.gnupg and ~/.gitconfig as they were. A key can come back
without git being told to sign with it, or without GitHub having it, so
GitHub shows the commits as Unverified. Restore adds the steps to its
checklist and doctor reports them; both use check().

Nothing here changes anything. It reads git's global settings and gpg's keys
and, when online, the public GPG keys of the signed-in GitHub account.
"""

import json
import os
import shlex
import subprocess

SKIPPED_FORMATS = ("ssh", "x509")  # signing that doesn't use GPG keys


def _run(cmd, timeout=15):
    """Standard output of a command, or None when it fails or can't run."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def _git(run, key, boolean=False):
    out = run(["git", "config", "--global"] + (["--type=bool"] if boolean else []) + ["--get", key])
    return out.strip() if out else ""


def gnupg_home():
    return os.environ.get("GNUPGHOME") or os.path.expanduser("~/.gnupg")


def secret_keys(run=_run):
    """This Mac's GPG keys that can sign and whose secret part is here."""
    if not os.path.isdir(gnupg_home()):
        return []  # gpg would create the folder just to say there are none
    out = run(["gpg", "--batch", "--list-secret-keys", "--with-colons", "--with-keygrip"])
    keys, cur, last = [], None, None
    for line in (out or "").splitlines():
        f = line.split(":")
        kind = f[0]
        if kind in ("sec", "ssb"):
            usable = len(f) > 14 and f[1] not in ("r", "e", "d", "i") and f[14] != "#"
            last = {"id": f[4].upper(), "grip": ""}
            if kind == "sec":
                cur = {"id": last["id"], "fpr": "", "uids": [], "parts": [last],
                       "usable": usable, "signs": usable and "S" in f[11]}
                keys.append(cur)
            elif cur:
                cur["parts"].append(last)
        elif kind == "fpr" and cur and not cur["fpr"] and last is cur["parts"][0]:
            cur["fpr"] = f[9].upper()
        elif kind == "grp" and last is not None:
            last["grip"] = f[9].upper()
        elif kind == "uid" and cur and f[1] not in ("r", "e"):
            cur["uids"].append(f[9].replace("\\x3a", ":"))
    return [k for k in keys if k["usable"] and k["signs"]]


def emails(key):
    out = []
    for uid in key["uids"]:
        if "<" in uid and uid.endswith(">"):
            out.append(uid[uid.rindex("<") + 1:-1].strip().lower())
    return out


def _uid_name(key):
    for uid in key["uids"]:
        name = uid.split("<")[0].strip()
        if name:
            return name
    return ""


def _matches(key, ref):
    ref = ref.upper().rstrip("!")
    ref = ref[2:] if ref.startswith("0X") else ref
    if not ref:
        return False
    return ref == key["fpr"] or key["fpr"].endswith(ref) or any(p["id"].endswith(ref) for p in key["parts"])


def has_passphrase(key, run=_run):
    """False only when gpg-agent says every part of the key is stored without one."""
    out = run(["gpg-connect-agent", "keyinfo --list", "/bye"])
    if out is None:
        return True
    clear = {ln.split()[2].upper() for ln in out.splitlines()
             if ln.startswith("S KEYINFO") and len(ln.split()) > 7 and ln.split()[7] == "C"}
    grips = [p["grip"] for p in key["parts"] if p["grip"]]
    return not grips or not all(g in clear for g in grips)


def has_pinentry_program():
    try:
        with open(os.path.join(gnupg_home(), "gpg-agent.conf"), encoding="utf-8") as f:
            return any(ln.split()[:1] == ["pinentry-program"] for ln in f)
    except OSError:
        return False


def github_keys(run=_run):
    """(login, public GPG keys) of the signed-in account; (None, None) when gh can't say."""
    login = run(["gh", "api", "user", "--jq", ".login"])
    if not login or not login.strip():
        return None, None
    login = login.strip()
    out = run(["gh", "api", f"users/{login}/gpg_keys"])
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    return (login, data) if isinstance(data, list) else (login, None)


def _on_github(key, gh):
    ids = {p["id"] for p in key["parts"]}
    for k in gh:
        if k.get("revoked"):
            continue
        theirs = [k.get("key_id")] + [s.get("key_id") for s in k.get("subkeys") or []]
        if any((i or "").upper() in ids for i in theirs):
            return k
    return None


def verified(gh_key):
    """Lower-cased addresses GitHub verified on its copy of a key."""
    return {(e.get("email") or "").lower() for e in gh_key.get("emails") or [] if e.get("verified")}


def check(online=True, run=_run):
    """What is left before GitHub shows signed commits as Verified.

    Returns {"applies", "key", "github", "problems"}. ``applies`` is False when
    there is nothing to sign with or git signs another way or was told not to;
    ``github`` is "has", "missing", "unknown", or None when not asked.
    Each problem is {"id", "what", "commands"}.
    """
    res = {"applies": False, "key": None, "github": None, "problems": []}
    keys = secret_keys(run)
    if not keys or _git(run, "gpg.format").lower() in SKIPPED_FORMATS \
            or _git(run, "commit.gpgsign", boolean=True) == "false":
        return res
    res["applies"] = True
    problems = res["problems"]

    def add(pid, what, *commands):
        problems.append({"id": pid, "what": what, "commands": list(commands)})

    shown = _git(run, "user.email")
    email = shown.lower()
    chosen = _git(run, "user.signingkey")
    key = next((k for k in keys if chosen and _matches(k, chosen)), None)
    if chosen and key is None:
        key = next((k for k in keys if email in emails(k)), keys[0])
        add("signingkey", f"user.signingkey is {chosen}, which is not one of this Mac's secret keys",
            f"git config --global user.signingkey {key['id']}")
    elif key is None:
        key = next((k for k in keys if email in emails(k)), keys[0])
        others = [k["id"] for k in keys if k is not key]
        add("signingkey", "Git doesn't know which key to sign with"
            + (f" (this Mac also has {', '.join(others)})" if others else ""),
            f"git config --global user.signingkey {key['id']}")
    res["key"] = key["id"]

    unsigned = [what for what in ("commit", "tag") if _git(run, f"{what}.gpgsign", boolean=True) != "true"]
    if unsigned:
        add("gpgsign", f"{' and '.join(w + 's' for w in unsigned).capitalize()} are not signed",
            *[f"git config --global {w}.gpgsign true" for w in unsigned])

    if not email:
        add("email", "user.email is not set, so GitHub can't match commits to you",
            f"git config --global user.email {shlex.quote(emails(key)[0] if emails(key) else 'you@example.com')}")
    elif email not in emails(key):
        name = _git(run, "user.name") or _uid_name(key) or "Your Name"
        on_key = ", ".join(emails(key)) or "no address"
        add("email", f"Commits use {shown}, but the key lists {on_key}; GitHub shows them as Unverified",
            f"gpg --quick-add-uid {key['fpr'] or key['id']} {shlex.quote(f'{name} <{shown}>')}")

    if has_passphrase(key, run) and not has_pinentry_program():
        add("pinentry", "gpg can only ask for the key's passphrase in a terminal, so signing from an editor or app fails",
            "brew install pinentry-mac",
            'echo "pinentry-program $(brew --prefix)/bin/pinentry-mac" >> ~/.gnupg/gpg-agent.conf',
            "gpgconf --kill gpg-agent")

    if online:
        upload = f"gpg --armor --export {key['id']} | gh gpg-key add -"
        login, gh = github_keys(run)
        if gh is None:
            res["github"] = "unknown"
            add("github", "Couldn't ask GitHub whether it has the key"
                + (" (gh is not signed in)" if login is None else "") + "; add it if gh gpg-key list doesn't show it",
                f"gh auth {'login' if login is None else 'refresh'} -h github.com -s write:gpg_key", upload)
        else:
            found = _on_github(key, gh)
            res["github"] = "has" if found else "missing"
            if not found:
                add("github", f"GitHub ({login}) doesn't have this key, so it can't verify the commits",
                    "gh auth refresh -h github.com -s write:gpg_key", upload)
            elif email and email not in verified(found):
                # GitHub reads the addresses when the key is added, so it must be added again.
                add("github", f"GitHub's copy of the key doesn't list {shown} as a verified address; add it again, "
                    f"and add {shown} at https://github.com/settings/emails if it isn't there",
                    "gh auth refresh -h github.com -s admin:gpg_key",
                    f"gh gpg-key delete {found.get('key_id')} --yes", upload)
    return res


def checklist(res):
    """Restore checklist lines, one per problem."""
    return [f"Git signing ({res['key']}): {p['what']}. Run: " + "; ".join(p["commands"]) for p in res["problems"]]
