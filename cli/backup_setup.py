#!/usr/bin/env python3
"""
First-time backup setup, shared by the CLI (`bushel backup setup`), the TUI
(Backup screen → [U]) and the GUI wizard.

* ``setup_checklist()`` – what is done / still missing.
* ``apply_setup(plan)``  – validate a whole setup plan, then save it once.
* ``run_interactive(io)`` – the prompt-driven wizard used by the CLI and TUI.

Stdlib only.
"""

import copy

import backup_config as bc
import backup_manager as bm
import backup_schedule as bs

DEST_KINDS = ("smb", "folder", "icloud", "onedrive")
DEFAULT_NAMES = {"smb": "nas", "folder": "local", "icloud": "icloud", "onedrive": "onedrive"}
RUN_CHOICES = ("none", "dry", "full")


class SetupError(Exception):
    """Invalid setup plan (nothing was saved)."""


# --------------------------------------------------------------------------
# State helpers
# --------------------------------------------------------------------------
def _setup_state(state=None):
    state = state if state is not None else bm.load_state()
    return state.setdefault("setup", {})


def record(key, value=True):
    """Persist a setup milestone (e.g. reviewed_at) in backup.json."""
    state = bm.load_state()
    _setup_state(state)[key] = value
    bm.save_state(state)


def real_home():
    import restore_manager as rm
    return rm.real_home()


# --------------------------------------------------------------------------
# Checklist
# --------------------------------------------------------------------------
def setup_checklist(cfg=None, state=None):
    """Ordered setup steps. ``complete`` is True once every required step is done."""
    try:
        cfg = cfg or bc.load_config()
    except bc.ConfigError as e:
        return {"complete": False, "error": str(e), "steps": [], "next_step": "Fix backup.toml: " + str(e)}
    state = state if state is not None else bm.display_state()[0]
    setup = state.get("setup", {})
    dstate = state.get("destinations", {})
    dests = cfg["destinations"]
    enabled = [d for d in dests if d.get("enabled", True)]
    names = {d["name"] for d in dests}
    tested = {n for n, ok in (setup.get("tested") or {}).items() if ok and n in names}
    succeeded = [d["name"] for d in dests if dstate.get(d["name"], {}).get("last_success")]
    reachable = tested | set(succeeded)
    secrets_on = bool(cfg["categories"].get("secrets"))
    pw = bm.has_passphrase(cfg["secrets"]["keychain_service"]) if secrets_on else False
    sch = cfg["schedule"]
    sch_on = sch.get("enabled", True)
    loaded = bs.is_loaded() if sch_on else False

    steps = [
        {"id": "destination", "label": "Choose where backups go", "required": True, "done": bool(enabled),
         "detail": ", ".join(d["name"] for d in enabled) if enabled else "no destination yet"},
        {"id": "reachable", "label": "Test the destination", "required": True, "done": bool(reachable),
         "detail": ", ".join(sorted(reachable)) if reachable else "not tested yet"},
        {"id": "categories", "label": "Review what gets backed up", "required": False,
         "done": bool(setup.get("reviewed_at")),
         "detail": f"{sum(1 for v in cfg['categories'].values() if v)}/{len(bc.CATEGORY_IDS)} categories on"},
        {"id": "secrets", "label": "Set the secrets passphrase", "required": True, "done": (not secrets_on) or pw,
         "detail": "stored in Keychain" if pw else ("secrets category off" if not secrets_on else "not set")},
        {"id": "schedule", "label": "Install the schedule", "required": True, "done": loaded or not sch_on,
         "detail": bs.describe(sch) + ("" if loaded or not sch_on else " (not loaded)")
         if sch_on else "disabled (manual backups only)"},
        {"id": "first_backup", "label": "Run the first backup", "required": True, "done": bool(succeeded),
         "detail": ", ".join(succeeded) if succeeded else "never completed"},
        {"id": "audit", "label": "Run a migration audit", "required": False, "done": bool(setup.get("audited_at")),
         "detail": setup.get("audited_at") or "optional"},
    ]
    todo = [s for s in steps if s["required"] and not s["done"]]
    return {"complete": not todo, "steps": steps, "next_step": todo[0]["label"] if todo else None,
            "launcher": bs.bushel_launcher()}


NETWORK_ACCESS_NOTE = ("macOS may ask to let Python (or your terminal) access files on a network volume. Choose Allow, "
                       "or backups to it will fail. Scheduled runs may ask separately.")
NETWORK_ACCESS_FIX = ("If you denied access, turn it on in System Settings → Privacy & Security → Files & Folders "
                      "→ Network Volumes.")


def test_destination(dest, notify=None, scan=False):
    """Test reachability and remember the result for the checklist."""
    if notify and dest["type"] == "smb":
        notify(NETWORK_ACCESS_NOTE)
    r = bm.test_destination(dest, notify=notify, scan=scan)
    if not r["ok"] and dest["type"] == "smb" and any(
            t in r["message"].lower() for t in ("not permitted", "permission denied", "not writable")):
        r["message"] += f". {NETWORK_ACCESS_FIX}"
    state = bm.load_state()
    _setup_state(state).setdefault("tested", {})[dest["name"]] = bool(r.get("ok"))
    bm.save_state(state)
    return r


def existing_backups(dest):
    """Machines already stored at a destination ([] when unreachable/empty)."""
    try:
        return bm.list_backups(dest).get("machines", [])
    except (bm.BackupError, bc.ConfigError, OSError):
        return []


def run_audit(cfg=None, progress=None, include_sizes=True):
    r = bm.audit(cfg, include_sizes=include_sizes, progress=progress)
    record("audited_at", bm.now_iso())
    return r


# --------------------------------------------------------------------------
# Apply a whole plan atomically
# --------------------------------------------------------------------------
def build_destination(spec):
    """{'name','kind'|'type','target'|'url'|'path','profile','keep_changed_days'} → destination dict."""
    kind = (spec.get("kind") or spec.get("type") or "").lower()
    if kind not in DEST_KINDS:
        raise SetupError(f"Destination type must be one of {', '.join(DEST_KINDS)}")
    name = (spec.get("name") or DEFAULT_NAMES[kind]).strip()
    if not name or any(c in name for c in "/ \t"):
        raise SetupError("Destination names must be a single word, e.g. nas")
    target = spec.get("target") or spec.get("url") or spec.get("path")
    try:
        return bc.make_destination(name, kind, target, profile=spec.get("profile") or None,
                                   keep_changed_days=spec.get("keep_changed_days"))
    except bc.ConfigError as e:
        raise SetupError(str(e))


def apply_setup(plan, cfg=None, install_schedule=True):
    """
    Validate every part of ``plan`` against a copy of the config, then save once.

    plan keys (all optional): destinations [spec…], categories {id: bool}, workspaces
    {roots, respect_gitignore, ignore_file}, photos_library (include|skip), passphrase, disable_secrets, schedule
    {frequency, time, weekday, catch_up, require_ac_power, enabled, priority}.
    Raises SetupError before anything is written when the plan is invalid.
    """
    base = cfg or bc.load_config()
    new = copy.deepcopy(base)
    warnings = []
    try:
        for spec in plan.get("destinations") or []:
            d = build_destination(spec)
            existing = [i for i, x in enumerate(new["destinations"]) if x["name"] == d["name"]]
            if existing:
                new["destinations"][existing[0]] = d
            else:
                bc.add_destination(new, d)
        cats = plan.get("categories") or {}
        for cid, on in cats.items():
            bc.set_categories(new, [cid], bool(on))
        if plan.get("disable_secrets"):
            new["categories"]["secrets"] = False
        ws = plan.get("workspaces") or {}
        if ws:
            bc.apply_workspaces(new, respect_gitignore=ws.get("respect_gitignore"),
                                ignore_file=ws.get("ignore_file") or None, roots=ws.get("roots"))
        if plan.get("photos_library"):
            bc.apply_photos(new, plan["photos_library"])
        sch = plan.get("schedule") or {}
        if sch:
            bc.apply_schedule(new, frequency=sch.get("frequency") or None, time=sch.get("time") or None,
                              weekday=sch.get("weekday"), catch_up=sch.get("catch_up"),
                              require_ac_power=sch.get("require_ac_power"), enabled=sch.get("enabled"),
                              priority=sch.get("priority"))
        bc.validate_config(new)
    except bc.ConfigError as e:
        raise SetupError(str(e))
    if not new["destinations"]:
        raise SetupError("Add at least one destination.")

    pw = plan.get("passphrase")
    if pw:
        if len(pw) < 12:
            raise SetupError("Use a passphrase of at least 12 characters.")
        try:
            bm.set_passphrase(new["secrets"]["keychain_service"], pw)
        except bm.BackupError as e:
            raise SetupError(str(e))
    elif new["categories"].get("secrets") and not bm.has_passphrase(new["secrets"]["keychain_service"]):
        warnings.append("Secrets are enabled but no passphrase is set: the encrypted bundle will be skipped.")

    bc.save_config(new)
    record("reviewed_at", bm.now_iso())

    schedule = {"installed": False, "loaded": False, "description": bs.describe(new["schedule"])}
    if install_schedule:
        if not real_home():
            warnings.append("Sandboxed HOME: the schedule LaunchAgent was not installed.")
        else:
            try:
                schedule = bs.install(new)
            except (RuntimeError, OSError) as e:
                warnings.append(f"Schedule not installed: {e}")
    return {"config_path": bc.get_config_path(), "destinations": [d["name"] for d in new["destinations"]],
            "schedule": schedule, "launcher": bs.bushel_launcher(),
            "passphrase_set": bool(pw) or bm.has_passphrase(new["secrets"]["keychain_service"]),
            "warnings": warnings}


# --------------------------------------------------------------------------
# Interactive wizard (CLI + TUI)
# --------------------------------------------------------------------------
class ConsoleIO:
    """Default prompt IO; the TUI passes its own object with the same methods."""

    def say(self, msg=""):
        print(msg, flush=True)

    def ask(self, prompt, default=""):
        hint = f" [{default}]" if default not in (None, "") else ""
        ans = input(f"{prompt}{hint}: ").strip()
        return ans or (default or "")

    def yes(self, prompt, default=True):
        ans = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not ans else ans in ("y", "yes")

    def secret(self, prompt):
        import getpass
        return getpass.getpass(f"{prompt}: ")


def print_checklist(cl, say):
    for s in cl.get("steps", []):
        mark = "✅" if s["done"] else ("○ " if s["required"] else "· ")
        opt = "" if s["required"] else " (optional)"
        say(f"  {mark} {s['label']}{opt} — {s['detail']}")
    if cl.get("error"):
        say(f"  ⚠️  {cl['error']}")


def _ask_destination(io, cfg):
    kind = ""
    while kind not in DEST_KINDS:
        kind = io.ask(f"Destination type ({'/'.join(DEST_KINDS)})", "smb").lower()
    prompts = {"smb": ("NAS share URL (smb://host/share/Bushel)", ""),
               "folder": ("Folder path (external drive, etc.)", ""),
               "icloud": ("Sub-folder inside iCloud Drive", "Bushel"),
               "onedrive": ("Sub-folder inside OneDrive", "Bushel")}
    text, default = prompts[kind]
    target = io.ask(text, default)
    taken = {d["name"] for d in cfg["destinations"]}
    name = DEFAULT_NAMES[kind]
    if name in taken:
        name = f"{name}{len(taken) + 1}"
    name = io.ask("Name for this destination", name)
    profile = io.ask("Profile (full = everything, essentials = configs+secrets only)",
                     "essentials" if kind in ("icloud", "onedrive") else "full")
    return {"name": name, "kind": kind, "target": target, "profile": profile}


def run_interactive(io=None, cfg=None):
    """Prompt through the whole setup. Returns {'applied', 'backup', 'audit'} (or {'cancelled': True})."""
    io = io or ConsoleIO()
    cfg = cfg or bc.load_config()
    io.say("🧭 Bushel backup setup")
    io.say("   Software is reinstalled from an inventory, so only configs, secrets (encrypted)")
    io.say("   and your own files are copied. Press Enter to accept the [default].")
    io.say("")
    print_checklist(setup_checklist(cfg), io.say)
    io.say("")
    plan = {"destinations": []}

    # 1. Destinations ---------------------------------------------------------
    io.say("── 1/5 Destinations ─────────────────────────────")
    for d in cfg["destinations"]:
        io.say(f"   existing: {d['name']} ({d['type']} {d.get('url') or d.get('path')}, {d.get('profile')})")
    add_more = io.yes("Add a destination?", default=not cfg["destinations"])
    working = copy.deepcopy(cfg)
    while add_more:
        spec = _ask_destination(io, working)
        try:
            dest = build_destination(spec)
        except SetupError as e:
            io.say(f"❌ {e}")
            add_more = io.yes("Try again?", True)
            continue
        if io.yes(f"Test '{dest['name']}' now?", True):
            r = test_destination(dest, notify=lambda m: io.say(f"   ⏳ {m}"), scan=True)
            io.say(f"   {'✅' if r['ok'] else '❌'} {r['message']}"
                   + (f" — {bm.human_bytes(r.get('free_bytes'))} free" if r.get("ok") else ""))
            if r["ok"]:
                found = r.get("machines")
                if found:
                    io.say(f"   ℹ️  Found existing backups: {', '.join(m['machine_id'] for m in found)}")
                    io.say(f"      Setting up a new Mac? Restore with: bushel restore --from {dest['name']} --dry-run")
            elif not io.yes("Save it anyway?", False):
                add_more = io.yes("Add a different destination?", True)
                continue
        plan["destinations"].append(spec)
        working["destinations"] = [x for x in working["destinations"] if x["name"] != dest["name"]] + [dest]
        add_more = io.yes("Add another destination (e.g. cloud as well as NAS)?", False)
    if not working["destinations"]:
        io.say("❌ A destination is required. Nothing was saved.")
        return {"cancelled": True}

    # 2. Categories -----------------------------------------------------------
    io.say("── 2/5 What to back up ──────────────────────────")
    rows = bc.category_rows(cfg)
    for r in rows:
        io.say(f"   [{'x' if r['enabled'] else ' '}] {r['id']:<14} {r['label']}")
    if not io.yes("Keep this selection?", True):
        plan["categories"] = {r["id"]: io.yes(f"   Back up {r['id']}?", r["enabled"]) for r in rows}
    cats = dict(cfg["categories"], **plan.get("categories", {}))
    if cats.get("user_data"):
        io.say(f"   Photos: {bc.PHOTOS_HELP}")
        keep = io.yes("Include the Photos library?", cfg["paths"].get("photos_library", "include") == "include")
        plan["photos_library"] = "include" if keep else "skip"
    if cats.get("workspaces"):
        ws = cfg["workspaces"]
        roots = io.ask("Workspace folders (comma separated)", ", ".join(ws["roots"]))
        io.say(f"   .gitignore: {bc.GITIGNORE_HELP}")
        plan["workspaces"] = {
            "roots": [r.strip() for r in roots.split(",") if r.strip()],
            "respect_gitignore": io.yes("Skip files ignored by each repo's .gitignore?", ws["respect_gitignore"]),
        }

    # 3. Secrets --------------------------------------------------------------
    io.say("── 3/5 Secrets ──────────────────────────────────")
    if cats.get("secrets"):
        have = bm.has_passphrase(cfg["secrets"]["keychain_service"])
        if have:
            io.say("   🔑 A passphrase is already stored in your Keychain.")
        if io.yes("Change the passphrase?" if have else "Set the encrypted-secrets passphrase now?", not have):
            for _ in range(3):
                pw = io.secret("Passphrase (min 12 chars)")
                if len(pw) < 12:
                    io.say("   ❌ Too short.")
                    continue
                if pw != io.secret("Repeat passphrase"):
                    io.say("   ❌ Passphrases don't match.")
                    continue
                plan["passphrase"] = pw
                io.say("   ⚠️  Also save it in a password manager: the new Mac needs it to restore.")
                break
        elif not have and io.yes("Turn off the secrets category instead?", False):
            plan["disable_secrets"] = True
    else:
        io.say("   Secrets category is off.")

    # 4. Schedule -------------------------------------------------------------
    io.say("── 4/5 Schedule ─────────────────────────────────")
    sch = cfg["schedule"]
    freq = ""
    while freq not in bc.VALID_FREQUENCIES + ("off",):
        freq = io.ask("How often? (hourly/daily/weekly/off)",
                      sch["frequency"] if sch.get("enabled", True) else "off").lower()
    sp = {"enabled": freq != "off"}
    if freq != "off":
        sp["frequency"] = freq
        sp["time"] = io.ask("Time (e.g. 02:00, 9pm)", f"{sch['hour']:02d}:{sch['minute']:02d}")
        if freq == "weekly":
            sp["weekday"] = io.ask("Weekday", bc.WEEKDAY_NAMES[int(sch.get("weekday", 0))])
        sp["catch_up"] = io.yes("Run a missed backup as soon as the Mac is back on?", sch.get("catch_up", True))
    plan["schedule"] = sp
    io.say(f"   Scheduled runs use: {bs.bushel_launcher()}")

    # 5. Save + first run -----------------------------------------------------
    io.say("── 5/5 Save & first backup ──────────────────────")
    try:
        res = apply_setup(plan, cfg=cfg)
    except SetupError as e:
        io.say(f"❌ {e}  (nothing was saved)")
        return {"cancelled": True, "error": str(e)}
    io.say(f"✅ Saved {res['config_path']}")
    io.say(f"   Schedule: {res['schedule']['description']}"
           + (" — loaded" if res["schedule"].get("loaded") else ""))
    for w in res["warnings"]:
        io.say(f"   ⚠️  {w}")
    out = {"applied": res, "audit": None, "backup": None}
    if io.yes("Run a migration audit (unpushed repos, manual apps, size estimate)?", False):
        a = run_audit(progress=io.say)
        out["audit"] = {"ready": a["ready"], "warnings": a["warnings"]}
        for w in a["warnings"] or ["No warnings: ready to migrate."]:
            io.say(f"   • {w}")
    choice = ""
    while choice not in RUN_CHOICES:
        choice = io.ask("First backup: full / dry (preview only) / none", "full").lower()
    if choice != "none":
        try:
            r = bm.run_backup(dry_run=choice == "dry", progress=io.say)
        except bm.BackupBusy:
            out["backup"] = {"busy": True}
            io.say("ℹ️  A backup is already running (probably the scheduled one). Your settings are saved.")
            io.say(f"   Follow it with: tail -f {bs.LOG_PATH}")
            return out
        out["backup"] = {"success": r.get("success"), "dry_run": choice == "dry",
                         "destinations": [{"name": d["name"], "status": d["status"], "message": d.get("message")}
                                          for d in r.get("destinations", [])]}
        for d in out["backup"]["destinations"]:
            io.say(f"   {'✅' if d['status'] == 'ok' else '⚠️ '} {d['name']}: {d['status']} — {d['message']}")
    io.say("")
    print_checklist(setup_checklist(), io.say)
    return out


def run_noninteractive(plan, run="none", progress=None):
    """apply_setup + optional first run (used by the CLI flags and the GUI)."""
    res = apply_setup(plan)
    out = {"applied": res, "backup": None}
    if run in ("dry", "full"):
        r = bm.run_backup(dry_run=run == "dry", progress=progress)
        out["backup"] = r
    out["checklist"] = setup_checklist()
    return out


__all__ = ["setup_checklist", "apply_setup", "run_interactive", "run_noninteractive", "test_destination",
           "existing_backups", "run_audit", "SetupError", "ConsoleIO", "print_checklist"]
