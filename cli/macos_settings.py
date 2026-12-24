#!/usr/bin/env python3
"""
macOS settings in a backup: Dock, Finder, keyboard, trackpad, Terminal, screen timeouts, default browser.

* ``capture``        – read them on the old Mac (into the inventory).
* ``apply_defaults`` – write the preferences on the new one.
* ``power_changes``  – the pmset values that differ; setting them needs an administrator password.

Only the settings named here are touched. The rest of a preference domain belongs to one Mac or one
macOS version, so whole domains are never copied. Stdlib only.
"""

import fnmatch
import os
import plistlib
import re
import shutil
import tempfile

import backup_config as bc
import backup_manager as bm

FILENAME = "macos-settings.plist"
TERMINAL = "com.apple.Terminal"
_TRACKPAD = ["Trackpad*", "Clicking", "Dragging", "DragLock", "ActuateDetents", "FirstClickThreshold",
             "SecondClickThreshold", "ForceSuppressed", "USBMouseStopsTrackpad"]

# (domain, belongs to this host only) -> (label, keys)
DOMAINS = {
    ("com.apple.dock", False): ("Dock & Mission Control", [
        "tilesize", "largesize", "magnification", "orientation", "autohide", "autohide-delay",
        "autohide-time-modifier", "mineffect", "minimize-to-application", "launchanim", "show-recents",
        "show-process-indicators", "static-only", "scroll-to-open", "mru-spaces", "expose-group-apps",
        "show*GestureEnabled", "wvous-*", "persistent-apps", "persistent-others"]),
    ("com.apple.finder", False): ("Finder", [
        "AppleShowAllFiles", "ShowPathbar", "ShowStatusBar", "ShowSidebar", "FXPreferredViewStyle",
        "FXDefaultSearchScope", "FXEnableExtensionChangeWarning", "FXRemoveOldTrashItems", "WarnOnEmptyTrash",
        "_FXShowPosixPathInTitle", "_FXSortFoldersFirst*", "Show*OnDesktop", "NewWindowTarget*", "QuitMenuItem"]),
    ("NSGlobalDomain", False): ("Appearance, keyboard & mouse", [
        "AppleInterfaceStyle*", "AppleAccentColor", "AppleHighlightColor", "AppleShowAllExtensions",
        "AppleShowScrollBars", "AppleScrollerPagingBehavior", "AppleActionOnDoubleClick", "AppleWindowTabbingMode",
        "AppleICUForce24HourTime", "AppleFirstWeekday", "AppleKeyboardUIMode", "AppleMenuBarVisibleInFullscreen",
        "_HIHideMenuBar", "KeyRepeat", "InitialKeyRepeat", "ApplePressAndHoldEnabled", "NSAutomatic*Enabled",
        "NSTableViewDefaultSizeMode", "NSQuitAlwaysKeepsWindows", "NSCloseAlwaysConfirmsChanges",
        "com.apple.swipescrolldirection", "com.apple.keyboard.fnState", "com.apple.trackpad.*",
        "com.apple.mouse.*", "com.apple.sound.beep.*"]),
    ("NSGlobalDomain", True): ("Tap to click", ["com.apple.mouse.tapBehavior"]),
    ("com.apple.AppleMultitouchTrackpad", False): ("Trackpad", _TRACKPAD),
    ("com.apple.driver.AppleBluetoothMultitouch.trackpad", False): ("Bluetooth trackpad", _TRACKPAD),
    ("com.apple.symbolichotkeys", False): ("Keyboard shortcuts", ["AppleSymbolicHotKeys"]),
    ("com.apple.WindowManager", False): ("Windows & Stage Manager", [
        "GloballyEnabled", "AutoHide", "Enable*", "HideDesktop", "StageManagerHideWidgets", "Standard*",
        "AppWindowGroupingBehavior"]),
    ("com.apple.screencapture", False): ("Screenshots", [
        "location", "type", "disable-shadow", "show-thumbnail", "include-date", "target", "style"]),
    ("com.apple.menuextra.clock", False): ("Menu bar clock", ["Show*", "IsAnalog", "FlashDateSeparators", "DateFormat"]),
    ("com.apple.controlcenter", True): ("Menu bar items", [
        "BatteryShowPercentage", "AirDrop", "Battery", "Bluetooth", "Display", "FocusModes", "NowPlaying",
        "ScreenMirroring", "Sound", "UserSwitcher", "WiFi"]),
    ("com.apple.screensaver", True): ("Screen saver delay", ["idleTime", "showClock"]),
    (TERMINAL, False): ("Terminal profiles & font", [
        "Window Settings", "Default Window Settings", "Startup Window Settings"]),
}
POWER_KEYS = ("displaysleep", "sleep", "disksleep", "womp", "powernap", "lessbright", "lowpowermode", "powermode")
_POWER_SOURCES = {"Battery Power": "-b", "AC Power": "-c"}
SCHEMES = ("https", "mailto")


def _defaults(host):
    return ["defaults"] + (["-currentHost"] if host else [])


def _read_domain(domain, host):
    """The domain's settings, {} when it has none yet, None when it can't be read."""
    rc, out, err = bm._run(_defaults(host) + ["export", domain, "-"], timeout=30)
    if rc != 0:
        return {} if "does not exist" in err else None
    try:
        data = plistlib.loads(out.encode("utf-8"))
    except Exception:  # plistlib raises many kinds for damaged data
        return None
    return data if isinstance(data, dict) else None


def _wanted(domain, host, values):
    keys = DOMAINS[(domain, host)][1]
    return {k: v for k, v in values.items() if any(fnmatch.fnmatchcase(k, p) for p in keys)}


def power_settings():
    """{"-b": {"displaysleep": 2, ...}, "-c": {...}}: battery and power adapter."""
    rc, out, _ = bm._run(["pmset", "-g", "custom"], timeout=30)
    found, source = {}, None
    for ln in out.splitlines() if rc == 0 else []:
        if ln and not ln[0].isspace():
            source = _POWER_SOURCES.get(ln.strip().rstrip(":"))
            continue
        m = re.match(r"\s+(\w+)\s+(\d+)(?:\s|$)", ln)
        if source and m and m.group(1) in POWER_KEYS:
            found.setdefault(source, {})[m.group(1)] = int(m.group(2))
    return found


def default_apps():
    """{"https": bundle id, "mailto": ...}. Nothing for Apple's own defaults, which are not recorded."""
    path = os.path.join(bc.home_dir(), "Library/Preferences/com.apple.LaunchServices",
                        "com.apple.launchservices.secure.plist")
    try:
        with open(path, "rb") as f:
            handlers = plistlib.load(f).get("LSHandlers") or []
    except Exception:
        return {}
    found = {}
    for h in handlers:
        app = h.get("LSHandlerRoleAll") or h.get("LSHandlerRoleViewer")
        if h.get("LSHandlerURLScheme") in SCHEMES and app and app != "-":
            found[h["LSHandlerURLScheme"]] = app
    return found


def capture(path):
    """Write this Mac's settings to path. False when there is nothing to record."""
    import restore_manager as rm

    # `defaults` reads the login user's settings even when HOME is overridden (sandbox tests)
    if not shutil.which("defaults") or not rm.real_home():
        return False
    domains = []
    for domain, host in DOMAINS:
        values = _wanted(domain, host, _read_domain(domain, host) or {})
        if values:
            domains.append({"domain": domain, "host": host, "values": values})
    data = {"format": 1, "home": bc.home_dir(), "domains": domains, "power": power_settings(),
            "default_apps": default_apps()}
    if not (domains or data["power"] or data["default_apps"]):
        return False
    with open(path, "wb") as f:
        plistlib.dump(data, f)
    return True


def load(path):
    try:
        with open(path, "rb") as f:
            data = plistlib.load(f)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _without_old_home(values, old_home):
    """Leave out what points into a home folder this Mac doesn't have (the user name changed)."""
    if not old_home or old_home == bc.home_dir():
        return values

    def points_there(v):
        return re.search(re.escape(old_home) + r"(?![\w.-])", plistlib.dumps({"v": v}).decode("utf-8")) is not None

    out = {}
    for k, v in values.items():
        if isinstance(v, list):
            v = [x for x in v if not points_there(x)]
        elif isinstance(v, str) and points_there(v):
            continue
        out[k] = v
    return out


def apply_defaults(data, dry_run, keep_dir):
    """Write the recorded preferences. Returns {"changed": [labels], "domains": [...], "failed": [...], "saved": path}."""
    result = {"changed": [], "domains": [], "failed": [], "saved": None}
    todo, before = [], []
    for item in data.get("domains") or []:
        domain, host = item.get("domain"), bool(item.get("host"))
        if (domain, host) not in DOMAINS:
            continue
        label = DOMAINS[(domain, host)][0]
        here = _read_domain(domain, host)
        if here is None:  # never import over something that could not be read
            result["failed"].append(label)
            continue
        new = {}
        for k, v in _without_old_home(_wanted(domain, host, item.get("values") or {}), data.get("home")).items():
            if isinstance(v, dict) and isinstance(here.get(k), dict):
                v = {**here[k], **v}  # Terminal profiles and shortcuts only this Mac has stay
            if k not in here or here[k] != v:
                new[k] = v
        if new:
            todo.append((domain, host, label, {**here, **new}))
            before.append({"domain": domain, "host": host, "values": {k: here[k] for k in new if k in here},
                           "added": [k for k in new if k not in here]})
    if dry_run or not todo:
        result["changed"] = [label for _, _, label, _ in todo]
        result["domains"] = [d for d, _, _, _ in todo]
        return result
    os.makedirs(keep_dir, exist_ok=True)
    fd, result["saved"] = tempfile.mkstemp(prefix="macos-settings-before-", suffix=".plist", dir=keep_dir)
    with os.fdopen(fd, "wb") as f:
        plistlib.dump({"format": 1, "domains": before}, f)
    with tempfile.TemporaryDirectory(prefix="bushel-settings-") as work:
        for n, (domain, host, label, values) in enumerate(todo):
            src = os.path.join(work, f"{n}.plist")
            with open(src, "wb") as f:
                plistlib.dump(values, f)
            if bm._run(_defaults(host) + ["import", domain, src], timeout=30)[0] == 0:
                result["changed"].append(label)
                result["domains"].append(domain)
            else:
                result["failed"].append(label)
    for app, uses in (("Dock", ("com.apple.dock",)), ("Finder", ("com.apple.finder", "NSGlobalDomain")),
                      ("SystemUIServer", ("com.apple.screencapture", "com.apple.menuextra.clock")),
                      ("ControlCenter", ("com.apple.controlcenter", "com.apple.menuextra.clock"))):
        if any(d in uses for d in result["domains"]):
            bm._run(["killall", app], timeout=15)  # macOS starts them again, with the new settings
    return result


def power_changes(data):
    """[(source flag, key, value), ...] that this Mac doesn't have yet."""
    here, rows = power_settings(), []
    for source, values in sorted((data.get("power") or {}).items()):
        if source not in _POWER_SOURCES.values() or (here and source not in here):
            continue  # a desktop Mac has no battery settings
        for key, value in sorted(values.items()):
            known = here.get(source, {})
            if key in POWER_KEYS and isinstance(value, int) and known.get(key) != value and (not here or key in known):
                rows.append((source, key, str(value)))
    return rows


def has_terminal_profiles(data):
    return any(i.get("domain") == TERMINAL for i in (data or {}).get("domains") or [])
