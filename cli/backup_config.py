#!/usr/bin/env python3
"""
Backup configuration shared by the CLI, TUI and GUI.

User-specific settings live OUTSIDE the repository (they contain personal NAS
paths, hostnames and folder names):

  ~/.config/bushel/backup.toml        main settings (destinations, schedule, categories, paths)
  ~/.config/bushel/backup-excludes    well-known dependency/build folders (gitignore syntax, prefilled)

Both are created with documented defaults on first use. ``BUSHEL_CONFIG_DIR``
overrides the directory (used by tests and isolated runs).
"""

import copy
import glob
import json
import os
import re
import socket
import subprocess
import tomllib

CONFIG_DIR_ENV = "BUSHEL_CONFIG_DIR"
CONFIG_FILENAME = "backup.toml"
EXCLUDES_FILENAME = "backup-excludes"

VALID_FREQUENCIES = ("hourly", "daily", "weekly")
PHOTOS_MODES = ("include", "skip")
PHOTOS_SUFFIX = ".photoslibrary"
PHOTOS_HELP = ("include backs up the Photos library as it is on this Mac. skip leaves it out: choose it only if "
               "your photos are fully synced to iCloud Photos or copied elsewhere. iCloud is sync, not a backup.")
GITIGNORE_HELP = ("Yes skips files git ignores, such as local databases, uploads and logs; git can't bring those back. "
                  "Secret files such as .env are still backed up, encrypted, if the secrets category is on and a "
                  "passphrase is set. No backs up the ignored files too and can be much larger. Dependency folders "
                  "(node_modules, .venv, ...) in backup-excludes are skipped either way. Use .bushelignore to leave "
                  "out more.")
VALID_PRIORITIES =("auto", "normal", "low")
VALID_DEST_TYPES = ("smb", "folder")
VALID_PROFILES = ("full", "essentials")
CATEGORY_IDS = ("inventory", "dotfiles", "app_configs", "secrets", "user_data", "workspaces", "shell_history", "home")
ESSENTIAL_CATEGORIES = ("inventory", "dotfiles", "app_configs", "secrets", "shell_history")

CATEGORY_LABELS = {
    "inventory": "Software inventory (Brewfile, App Store, VS Code, global tools, manual apps)",
    "dotfiles": "Shell & tool dotfiles",
    "app_configs": "Application settings (configs only, never caches)",
    "secrets": "Secrets (encrypted disk image)",
    "user_data": "Personal folders (Pictures, Music, ...)",
    "workspaces": "Code workspaces (smart: skips dependencies & ignored files)",
    "shell_history": "Shell history",
    "home": "Everything else in the home folder (skips caches, SDKs, models and other re-creatable data)",
}

# Built in, not settings: a user's own lists replace the defaults, so these must reach everyone.
# Home-relative, gitignore syntax. Only used by the `home` category; [home] include/exclude adjust them.
HOME_EXCLUDES = [
    "/Library/", "/Applications/", "/.Trash/", "/tmp/", "/OrbStack/", "/.DS_Store", "/.CFUserTextEncoding",
    ".Trashes/", ".Spotlight-V100/", ".fseventsd/", ".TemporaryItems/",  # what macOS keeps on every volume
    "/.claude.json.backup*",  # old copies of a file that is only backed up encrypted
    # Bushel itself: its settings travel with the inventory, and its state belongs to one Mac
    "/.config/bushel/", "/.local/state/bushel/", "/.local/share/bushel/", "/.mac-os-setup/",
    # caches and shell leftovers
    "/.cache/", "/.npm/", "/.zcompdump*", "/.ansible/tmp/", "/.ansible/cp/", "/.kube/cache/", "/.swiftpm/cache/",
    "/.bun/install/cache/", "/.pub-cache/", "/.cocoapods/", "/.expo/", "/.conda/pkgs/", "/.terraform.d/plugin-cache/",
    "/.local/share/Trash/",
    # toolchains, SDKs and packages that the inventory or a build brings back
    "/.rustup/", "/.cargo/registry/", "/.cargo/git/", "/.cargo/bin/", "/.nvm/", "/.sdkman/", "/.pyenv/versions/",
    "/.rbenv/versions/", "/.dotnet/", "/.nuget/packages/", "/.gem/", "/.m2/repository/", "/.gradle/*",
    "!/.gradle/gradle.properties", "!/.gradle/init.gradle", "!/.gradle/init.d/", "/go/pkg/", "/.oh-my-zsh/",
    "/miniconda3/", "/anaconda3/", "/.deno/", "/.homebrew/", "/.local/pipx/", "/.local/share/pipx/",
    "/.local/share/uv/", "/.local/share/claude/", "/.vscode/extensions/", "/.vscode-insiders/extensions/",
    "/.kiro/extensions/", "/.cursor/extensions/", "/.ansible/galaxy_cache/", "/.config/configstore/",
    # emulators, virtual machines, containers
    "/.android/avd/", "/.android/cache/", "/.android/build-cache/", "/.android/sdk/", "/.local/share/containers/",
    "/.colima/", "/.lima/", "/.orbstack/", "/.docker/",
    # downloaded models
    "/.lmstudio/models/", "/.lmstudio/extensions/", "/.lmstudio/bin/", "/.lmstudio/.internal/", "/.ollama/models/",
    # assistants: keep conversations and settings, skip downloads, scratch files and browser profiles
    "/.codex/.tmp/", "/.codex/plugins/", "/.codex/computer-use/", "/.codex/log/", "/.claude/downloads/",
    "/.claude/plugins/cache/", "/.claude/plugins/marketplaces/", "/.claude/shell-snapshots/", "/.claude/debug/",
    "/.claude/telemetry/", "/.claude/statsig/",
    "/.claude/cache/", "/.claude/backups/", "/.claude/ide/", "/.claude/sessions/*.key", "/.copilot/ide/",
    "/.codex/cache/", "/.codex/vendor_imports/", "/.gemini/antigravity-cli/cache/", "/.gemini/antigravity-cli/updater/",
    "/.gemini/tmp/", "/.gemini/antigravity/log/",
    "/.gemini/antigravity-browser-profile/", "/.config/browseruse/",
]
HOME_LIMIT_MB = 1024  # a bigger top-level item that nobody decided about is reported instead of copied

# In the home category these go to the encrypted bundle, whatever the case of the name.
HOME_SECRET_PATTERNS = [
    "auth.json", "oauth_creds.json", "credentials", "credentials.txt", "credentials.json", "credentials.toml",
    "credentials.yml", "credentials.yaml", "credentials.ini", "credentials.csv", ".git-credentials",
    "gradle.properties", "*.mobileprovision", "*token", "*token.txt", "*token.json",
    "*.privatekey", "nuget.config", "passwords*", "passwd", "identities", "*.vnc",
]
# ... and so do small private (owner-only) files in dot folders, except what changes on every run.
HOME_PRIVATE_MAX = 256 * 1024
HOME_PRIVATE_SUFFIXES = ("", ".json", ".toml", ".yml", ".yaml", ".conf", ".cfg", ".ini", ".txt", ".xml")
HOME_PRIVATE_SKIP = ["*history*", "*log*", "*.lock", "*lock*", "*.pid", ".viminfo", ".lesshst"]
HOME_PRIVATE_SKIP_DIRS = {"projects", "sessions", "conversations", "brain", "history", "file-history", "logs", "log",
                          "todos", "tasks", "backups", "tmp", "paste-cache", ".zsh_sessions"}

# Application settings outside the home category (it skips Library) that the defaults used to miss.
BUILTIN_APP_CONFIGS = [
    "Library/Application Support/bruno/preferences.json",
    "Library/Application Support/bruno/default-workspace",
    "Library/Application Support/copyq",
    "Library/Application Support/Mullvad VPN/gui_settings.json",
    "Library/Fonts/MesloLGS NF*.ttf",  # Terminal profiles name this font; not from a Homebrew cask
]
BUILTIN_SECRET_PATHS = [
    "Library/Application Support/Claude/claude_desktop_config.json",  # MCP servers' tokens
    "Library/Application Support/bruno/oauth2.json",
    "Library/Application Support/bruno/secrets.json",
    "Library/Application Support/bruno/cookies.json",
    ".m2/settings.xml",
    ".m2/settings-security.xml",
    # VPN profiles contain private keys
    "Library/Application Support/OpenVPN Connect/profiles",
    "Library/Application Support/OpenVPN Connect/*.json",
    "Library/Application Support/Tunnelblick/Configurations",
    "Library/Application Support/Viscosity/OpenVPN",
]

# Well-known, re-creatable dependency / build / cache folders. Gitignore syntax;
# unanchored patterns match at any depth inside every backed-up folder.
DEFAULT_DEPENDENCY_EXCLUDES = [
    "# JavaScript / TypeScript",
    "node_modules/",
    "bower_components/",
    ".pnpm-store/",
    ".yarn/cache/",
    ".next/",
    ".nuxt/",
    ".svelte-kit/",
    ".angular/",
    ".turbo/",
    ".parcel-cache/",
    ".vite/",
    ".expo/",
    ".docusaurus/",
    ".serverless/",
    "# Python",
    ".venv/",
    "venv/",
    "__pycache__/",
    "*.pyc",
    "*.egg-info/",
    ".eggs/",
    ".tox/",
    ".nox/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".ipynb_checkpoints/",
    "# JVM / Android",
    ".gradle/",
    ".cxx/",
    ".externalNativeBuild/",
    "# Rust / Go / Zig / Haskell / Elm",
    "target/",
    ".zig-cache/",
    "zig-cache/",
    "zig-out/",
    ".stack-work/",
    "elm-stuff/",
    "# Apple platforms",
    "DerivedData/",
    "Pods/",
    ".build/",
    "# Dart / Flutter, Godot, Terraform",
    ".dart_tool/",
    ".godot/",
    ".terraform/",
    "# Generic build output & caches",
    "build/",
    "dist/",
    "coverage/",
    ".cache/",
    ".DS_Store",
]

DEFAULT_CONFIG = {
    "machine_id": "auto",
    "schedule": {
        "enabled": True,
        "frequency": "daily",
        "hour": 2,
        "minute": 0,
        "weekday": 0,
        "catch_up": True,
        "require_ac_power": False,
        "priority": "auto",
    },
    "categories": {cid: True for cid in CATEGORY_IDS},
    # `enabled` is saved here, not under [categories]: Bushel versions without this category refuse a
    # configuration that lists it, and that would stop their scheduled backups.
    "home": {"enabled": True, "include": [], "exclude": [], "limit_mb": HOME_LIMIT_MB},
    "hooks": {"pre_backup": []},
    "alerts": {"enabled": True},
    "workspaces": {
        "roots": ["~/workspaces"],
        "respect_gitignore": True,
        "ignore_file": ".bushelignore",
    },
    "secrets": {
        "keychain_service": "bushel-backup",
        "keep_bundles": 5,
        "paths": [
            ".ssh",
            ".gnupg",
            ".aws",
            ".netrc",
            ".npmrc",
            ".pypirc",
            ".docker/config.json",
            ".kube/config",
            ".config/gh/hosts.yml",
            ".claude.json",
        ],
        # Files matching these inside ANY backed-up folder go to the encrypted bundle,
        # never to the plain copy.
        "file_patterns": [
            ".env",
            ".env.*",
            "*.env",
            "*.pem",
            "*.key",
            "*.p12",
            "*.pfx",
            "*.keystore",
            "*.jks",
            "id_rsa*",
            "id_ed25519*",
            "id_ecdsa*",
            "credentials",
            "credentials.json",
            ".vault_pass*",
        ],
        "allow_patterns": ["*.example", "*.sample", "*.template", "*.dist", "*.pub"],
    },
    "paths": {
        "dotfiles": [
            ".zshrc",
            ".zshrc.d",
            ".zprofile",
            ".zshenv",
            ".zlogin",
            ".bashrc",
            ".bash_profile",
            ".profile",
            ".inputrc",
            ".p10k.zsh",
            ".vimrc",
            ".tmux.conf",
            ".editorconfig",
            ".gitconfig",
            ".gitignore_global",
            ".config/git",
            ".oh-my-zsh/custom",
        ],
        "app_configs": [
            ".config/gh/config.yml",
            ".config/kitty",
            ".config/copyq",
            ".config/opencode",
            ".config/herdr",
            ".config/lume",
            ".config/wireshark",
            ".config/containers/*.conf",
            "Library/Application Support/Code/User/settings.json",
            "Library/Application Support/Code/User/keybindings.json",
            "Library/Application Support/Code/User/snippets",
            "Library/Application Support/Code - Insiders/User/settings.json",
            "Library/Application Support/Code - Insiders/User/keybindings.json",
            "Library/Application Support/Code - Insiders/User/snippets",
            ".claude/settings.json",
            ".claude/settings.local.json",
            ".claude/keybindings.json",
            ".claude/CLAUDE.md",
            ".claude/agents",
            ".claude/commands",
            ".claude/skills",
            ".claude/plugins/*.json",
            ".claude/projects/*/memory",
            ".codex/config.toml",
            ".codex/AGENTS.md",
            ".codex/prompts",
            ".gemini/settings.json",
            ".gemini/GEMINI.md",
            ".copilot/config.json",
            ".copilot/mcp-config.json",
        ],
        # macOS preference domains exported with `defaults export` and restored with `defaults import`
        "preferences_domains": ["com.googlecode.iterm2"],
        "user_data": ["Desktop", "Documents", "Pictures", "Music", "Movies"],
        # Skip Desktop/Documents when iCloud "Desktop & Documents Folders" already syncs them
        "skip_icloud_synced": True,
        # Photos libraries: include | skip (`bushel backup photos`). Never skipped automatically.
        "photos_library": "include",
        "shell_history": [".zsh_history", ".bash_history"],
        # Home-relative paths/globs never backed up (in addition to backup-excludes)
        "exclude": [
            ".oh-my-zsh/custom/themes/powerlevel10k",
            ".oh-my-zsh/custom/plugins/zsh-autosuggestions",
            ".oh-my-zsh/custom/plugins/zsh-syntax-highlighting",
            ".ssh/agent*",
            ".gnupg/S.*",
            ".gnupg/*.lock",
        ],
    },
    "destinations": [],
}

DEST_DEFAULTS = {"enabled": True, "profile": "full", "keep_changed_days": 30}


class ConfigError(ValueError):
    """Invalid backup configuration (maps to CLI exit code 2)."""


# --------------------------------------------------------------------------
# Locations
# --------------------------------------------------------------------------
def get_config_dir():
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return os.path.expanduser(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = os.path.expanduser(xdg) if xdg else os.path.expanduser("~/.config")
    return os.path.join(base, "bushel")


def get_config_path():
    return os.path.join(get_config_dir(), CONFIG_FILENAME)


def get_excludes_path():
    return os.path.join(get_config_dir(), EXCLUDES_FILENAME)


def home_dir():
    return os.path.expanduser("~")


def expand_home(path):
    """Expand ~ and make home-relative paths absolute."""
    p = os.path.expanduser(str(path))
    if not os.path.isabs(p):
        p = os.path.join(home_dir(), p)
    return os.path.normpath(p)


# --------------------------------------------------------------------------
# Load / merge / validate
# --------------------------------------------------------------------------
def _deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def default_config():
    return copy.deepcopy(DEFAULT_CONFIG)


def load_config(path=None, create=True):
    """Return the effective config (defaults merged with the user's file).

    When ``create`` is true and no file exists yet, the documented default file
    and the prefilled excludes file are written.
    """
    path = path or get_config_path()
    if not os.path.exists(path):
        if create:
            init_config(path=path)
        return validate_config(default_config())
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from e
    cfg = _deep_merge(default_config(), data)
    # Configurations from before the home category existed keep backing up what they did until it is turned on.
    on = data.get("home", {}).get("enabled", data.get("categories", {}).get("home", False))
    cfg["categories"]["home"] = cfg["home"]["enabled"] = bool(on)
    # Destinations are a list: user file replaces, but each gets defaults.
    cfg["destinations"] = [dict(DEST_DEFAULTS, **d) for d in data.get("destinations", [])]
    if create:
        ensure_excludes_file()
    return validate_config(cfg)


def validate_config(cfg):
    sch = cfg["schedule"]
    if sch.get("frequency") not in VALID_FREQUENCIES:
        raise ConfigError(f"schedule.frequency must be one of {', '.join(VALID_FREQUENCIES)}")
    if sch.get("priority", "auto") not in VALID_PRIORITIES:
        raise ConfigError(f"schedule.priority must be one of {', '.join(VALID_PRIORITIES)}")
    for key, lo, hi in (("hour", 0, 23), ("minute", 0, 59), ("weekday", 0, 6)):
        v = sch.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise ConfigError(f"schedule.{key} must be an integer {lo}-{hi}")
    if cfg["paths"].get("photos_library", "include") not in PHOTOS_MODES:
        raise ConfigError(f"paths.photos_library must be one of {', '.join(PHOTOS_MODES)}")
    for cid in cfg["categories"]:
        if cid not in CATEGORY_IDS:
            raise ConfigError(f"Unknown category '{cid}' (valid: {', '.join(CATEGORY_IDS)})")
    home = cfg.get("home", {})
    for section, key in (("home", "include"), ("home", "exclude"), ("hooks", "pre_backup")):
        v = cfg.get(section, {}).get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ConfigError(f"{section}.{key} must be a list of text values")
    if not isinstance(cfg.get("alerts", {}).get("enabled", True), bool):
        raise ConfigError("alerts.enabled must be true or false")
    limit = home.get("limit_mb", HOME_LIMIT_MB)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ConfigError("home.limit_mb must be a whole number of 1 or more")
    names = set()
    for d in cfg["destinations"]:
        name = d.get("name")
        if not name or not re.fullmatch(r"[A-Za-z0-9_.-]+", str(name)):
            raise ConfigError("Every destination needs a 'name' (letters, digits, . _ -)")
        if name in names:
            raise ConfigError(f"Duplicate destination name '{name}'")
        names.add(name)
        if d.get("type") not in VALID_DEST_TYPES:
            raise ConfigError(f"Destination '{name}': type must be one of {', '.join(VALID_DEST_TYPES)}")
        if d["type"] == "smb" and not str(d.get("url", "")).startswith("smb://"):
            raise ConfigError(f"Destination '{name}': smb destinations need url = \"smb://host/share[/path]\"")
        if d["type"] == "folder" and not d.get("path"):
            raise ConfigError(f"Destination '{name}': folder destinations need a 'path'")
        if d.get("profile") not in VALID_PROFILES:
            raise ConfigError(f"Destination '{name}': profile must be one of {', '.join(VALID_PROFILES)}")
        if not isinstance(d.get("keep_changed_days"), int) or d["keep_changed_days"] < 0:
            raise ConfigError(f"Destination '{name}': keep_changed_days must be a non-negative integer")
    return cfg


def resolve_machine_id(cfg):
    """Folder name used for this Mac at every destination."""
    mid = str(cfg.get("machine_id") or "auto")
    if mid == "auto":
        name = ""
        try:
            name = subprocess.run(
                ["scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
        except Exception:
            pass
        mid = name or socket.gethostname().split(".")[0] or "mac"
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", mid).strip("-") or "mac"


def categories_for_destination(cfg, dest):
    """Enabled categories filtered by the destination's profile."""
    enabled = [c for c in CATEGORY_IDS if cfg["categories"].get(c)]
    if dest.get("profile") == "essentials":
        enabled = [c for c in enabled if c in ESSENTIAL_CATEGORIES]
    return enabled


# --------------------------------------------------------------------------
# Dependency excludes file
# --------------------------------------------------------------------------
EXCLUDES_HEADER = """\
# Bushel backup excludes — well-known dependency, build & cache folders.
#
# Gitignore syntax. A pattern without a slash matches at any depth inside every
# backed-up folder; a trailing slash matches folders only; '!' re-includes.
# Edit freely: remove lines to back those folders up, add your own below.
#
# Per-folder overrides: put a `.bushelignore` file (same syntax) in any folder.
# Inside git repositories, .gitignore is honored too when
# workspaces.respect_gitignore = true in backup.toml.
"""


def ensure_excludes_file(path=None):
    path = path or get_excludes_path()
    if os.path.exists(path):
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(EXCLUDES_HEADER + "\n" + "\n".join(DEFAULT_DEPENDENCY_EXCLUDES) + "\n")
    return path


def read_excludes(path=None):
    """Return the excludes file's pattern lines (comments and blanks removed)."""
    path = path or get_excludes_path()
    if not os.path.exists(path):
        return [p for p in DEFAULT_DEPENDENCY_EXCLUDES if not p.startswith("#")]
    with open(path, "r", encoding="utf-8") as f:
        return [ln.rstrip("\n") for ln in f if ln.strip() and not ln.lstrip().startswith("#")]


def write_excludes(patterns, path=None):
    path = path or get_excludes_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(EXCLUDES_HEADER + "\n" + "\n".join(p for p in patterns if p.strip()) + "\n")
    return path


# --------------------------------------------------------------------------
# TOML writer (schema-aware, keeps documentation comments on every save)
# --------------------------------------------------------------------------
def _toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        if not v:
            return "[]"
        items = ",\n".join(f"  {_toml_value(x)}" for x in v)
        return "[\n" + items + ",\n]"
    s = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


SECTION_DOCS = {
    "schedule": [
        "# When scheduled backups run. frequency: hourly | daily | weekly",
        "# weekday (weekly only): 0=Sunday ... 6=Saturday. hour/minute are local time.",
        "# catch_up: if the Mac was off/asleep or a destination was unreachable at the",
        "#   scheduled time, back up as soon as possible afterwards (checked hourly and at login).",
        "# priority (scheduled runs only; manual runs are always normal): auto | normal | low.",
        "#   auto = normal for a first or large backup, low (throttled by macOS) for small routine ones.",
    ],
    "categories": ["# What gets backed up. Destinations with profile = \"essentials\" only receive",
                   "# inventory, dotfiles, app_configs, secrets and shell_history."],
    "workspaces": [
        "# Smart code backup: folders listed in backup-excludes are skipped, plus",
        "# anything matched by a `.bushelignore` file. With respect_gitignore, files",
        "# ignored by git are skipped inside repositories (secrets such as .env are",
        "# still captured, but only inside the encrypted secrets bundle). Other ignored",
        "# files, such as local databases and uploads, are NOT backed up and git can't",
        "# bring them back.",
    ],
    "home": [
        "# Everything else in your home folder, minus a built-in list of caches, SDKs, models and other",
        "# re-creatable data. include: back these up even if they are large or on that list.",
        "# exclude: never back these up. A top-level item over limit_mb that is in neither list is not",
        "# copied; `bushel backup home` lists it until you decide.",
    ],
    "hooks": [
        "# Shell commands run before each real backup, e.g. a database dump into a backed-up folder:",
        "#   pre_backup = [\"pg_dump mydb > ~/docker/mydb.sql\"]",
        "# A command that fails marks the backup incomplete.",
    ],
    "alerts": [
        "# A notification when a scheduled backup fails, is incomplete or overdue (at most one a day per problem).",
    ],
    "secrets": [
        "# Secrets are packed into an AES-256 encrypted disk image at each destination.",
        "# The passphrase is stored in your login Keychain (`bushel backup secrets set-passphrase`).",
        "# KEEP A COPY OF THE PASSPHRASE IN A PASSWORD MANAGER — the new Mac needs it.",
    ],
    "paths": ["# Home-relative paths (globs allowed). Missing paths are skipped silently."],
}


def dump_config(cfg):
    lines = [
        "# Bushel backup configuration — personal; never commit this file.",
        "# Docs: README.md → Backup & Restore. Edit by hand or via `bushel backup ...` / GUI / TUI.",
        "",
        "# Folder name for this Mac at each destination (\"auto\" = local hostname).",
        f"machine_id = {_toml_value(cfg.get('machine_id', 'auto'))}",
        "",
    ]
    cats = dict(cfg.get("categories", {}))
    home = dict(cfg.get("home", {}))
    home["enabled"] = bool(cats.pop("home", home.get("enabled", False)))
    shown = dict(cfg, categories=cats, home=home)
    for section in ("schedule", "categories", "workspaces", "home", "hooks", "alerts", "secrets", "paths"):
        lines.extend(SECTION_DOCS.get(section, []))
        lines.append(f"[{section}]")
        for k, v in shown.get(section, {}).items():
            lines.append(f"{k} = {_toml_value(v)}")
        lines.append("")
    lines.append("# Backup destinations. Add as many as you like; each runs independently.")
    lines.append("#   type = \"smb\"     url = \"smb://host/share/Bushel\"   (NAS; credentials from Keychain)")
    lines.append("#   type = \"folder\"  path = \"/Volumes/Drive/Bushel\" or an iCloud Drive / OneDrive folder")
    lines.append("#   profile = \"full\" | \"essentials\"   keep_changed_days = days to keep replaced/deleted files")
    for d in cfg.get("destinations", []):
        lines.append("[[destinations]]")
        for k in ("name", "type", "url", "path", "profile", "enabled", "keep_changed_days"):
            if k in d and d[k] is not None:
                lines.append(f"{k} = {_toml_value(d[k])}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def save_config(cfg, path=None):
    path = path or get_config_path()
    validate_config(cfg)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(dump_config(cfg))
    # Round-trip check so a writer bug can never leave an unreadable config behind
    with open(tmp, "rb") as f:
        tomllib.load(f)
    os.replace(tmp, path)
    return path


def init_config(path=None, force=False):
    """Write the documented default config (and excludes file). Returns the path."""
    path = path or get_config_path()
    if os.path.exists(path) and not force:
        return path
    save_config(default_config(), path=path)
    ensure_excludes_file()
    return path


# --------------------------------------------------------------------------
# Destination helpers
# --------------------------------------------------------------------------
def icloud_drive_dir():
    return os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")


def onedrive_dirs():
    return sorted(glob.glob(os.path.expanduser("~/Library/CloudStorage/OneDrive*")))


def make_destination(name, kind, target=None, profile=None, keep_changed_days=None):
    """Build a destination dict from a preset kind: smb | folder | icloud | onedrive."""
    kind = (kind or "").lower()
    if kind == "smb":
        if not target or not str(target).startswith("smb://"):
            raise ConfigError("smb destinations need a URL like smb://host/share/Bushel")
        dest = {"name": name, "type": "smb", "url": str(target).rstrip("/")}
    elif kind == "folder":
        if not target:
            raise ConfigError("folder destinations need a path")
        dest = {"name": name, "type": "folder", "path": str(target)}
    elif kind == "icloud":
        base = icloud_drive_dir()
        if not os.path.isdir(base):
            raise ConfigError("iCloud Drive is not enabled on this Mac (System Settings → Apple Account → iCloud).")
        dest = {"name": name, "type": "folder", "path": os.path.join(base, target or "Bushel")}
        profile = profile or "essentials"
    elif kind == "onedrive":
        dirs = onedrive_dirs()
        if not dirs:
            raise ConfigError("No OneDrive folder found under ~/Library/CloudStorage (install & sign in to OneDrive first).")
        dest = {"name": name, "type": "folder", "path": os.path.join(dirs[0], target or "Bushel")}
        profile = profile or "essentials"
    else:
        raise ConfigError("Destination kind must be smb, folder, icloud or onedrive")
    dest["profile"] = profile or "full"
    dest["enabled"] = True
    dest["keep_changed_days"] = 30 if keep_changed_days is None else int(keep_changed_days)
    return dest


def add_destination(cfg, dest):
    if any(d["name"] == dest["name"] for d in cfg["destinations"]):
        raise ConfigError(f"A destination named '{dest['name']}' already exists")
    cfg["destinations"].append(dest)
    return validate_config(cfg)


def remove_destination(cfg, name):
    before = len(cfg["destinations"])
    cfg["destinations"] = [d for d in cfg["destinations"] if d["name"] != name]
    if len(cfg["destinations"]) == before:
        raise ConfigError(f"No destination named '{name}'")
    return cfg


def get_destination(cfg, name):
    for d in cfg["destinations"]:
        if d["name"] == name:
            return d
    raise ConfigError(f"No destination named '{name}'")


# --------------------------------------------------------------------------
# Shared mutations (CLI, TUI and GUI all go through these → identical validation)
# --------------------------------------------------------------------------
WEEKDAY_NAMES = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def parse_weekday(value):
    v = str(value).strip().lower()
    if v.isdigit() and 0 <= int(v) <= 6:
        return int(v)
    for i, name in enumerate(WEEKDAY_NAMES):
        if v in (name, name[:3]):
            return i
    raise ConfigError("Weekday must be 0-6 (0=Sunday) or a day name.")


def apply_schedule(cfg, frequency=None, time=None, weekday=None, catch_up=None, require_ac_power=None,
                   enabled=None, priority=None):
    """Update cfg['schedule'] in place; returns True when something changed."""
    from schedule_manager import parse_time_input

    sch = cfg["schedule"]
    before = dict(sch)
    if frequency is not None:
        if frequency not in VALID_FREQUENCIES:
            raise ConfigError(f"Frequency must be one of {', '.join(VALID_FREQUENCIES)}")
        sch["frequency"] = frequency
    if time:
        parsed = parse_time_input(str(time))
        if not parsed:
            raise ConfigError(f"Invalid time '{time}' (use HH:MM, 2:30pm, 9am).")
        sch["hour"], sch["minute"] = parsed
    if weekday not in (None, ""):
        sch["weekday"] = parse_weekday(weekday)
    if priority is not None:
        if priority not in VALID_PRIORITIES:
            raise ConfigError(f"Priority must be one of {', '.join(VALID_PRIORITIES)}")
        sch["priority"] = priority
    for key, val in (("catch_up", catch_up), ("require_ac_power", require_ac_power), ("enabled", enabled)):
        if val is not None:
            sch[key] = bool(val)
    validate_config(cfg)
    return sch != before


def apply_photos(cfg, mode):
    """Set whether Photos libraries are backed up; returns True when something changed."""
    if mode not in PHOTOS_MODES:
        raise ConfigError(f"Photos library must be one of {', '.join(PHOTOS_MODES)}")
    changed = cfg["paths"].get("photos_library") != mode
    cfg["paths"]["photos_library"] = mode
    return changed


def apply_workspaces(cfg, respect_gitignore=None, ignore_file=None, add_roots=(), remove_roots=(), roots=None):
    ws = cfg["workspaces"]
    before = json.dumps(ws, sort_keys=True)
    if respect_gitignore is not None:
        ws["respect_gitignore"] = bool(respect_gitignore)
    if ignore_file is not None:
        name = str(ignore_file).strip()
        if not name or "/" in name:
            raise ConfigError("The ignore file must be a plain file name, e.g. .bushelignore")
        ws["ignore_file"] = name
    if roots is not None:
        ws["roots"] = [str(r).strip() for r in roots if str(r).strip()]
    for r in add_roots or ():
        if r not in ws["roots"]:
            ws["roots"].append(r)
    for r in remove_roots or ():
        if r in ws["roots"]:
            ws["roots"].remove(r)
    return json.dumps(ws, sort_keys=True) != before


def set_categories(cfg, ids, enabled):
    ids = list(CATEGORY_IDS) if list(ids) == ["all"] else list(ids)
    if not ids:
        raise ConfigError("Give one or more category IDs (or 'all').")
    bad = [i for i in ids if i not in CATEGORY_IDS]
    if bad:
        raise ConfigError(f"Unknown category: {', '.join(bad)} (valid: {', '.join(CATEGORY_IDS)})")
    for i in ids:
        cfg["categories"][i] = bool(enabled)
    return cfg


def clean_home_item(value):
    """'~/pinokio/' → 'pinokio'. Only paths inside the home folder."""
    text = str(value).strip()
    rel = os.path.relpath(expand_home(text), home_dir()) if text else "."
    if rel == "." or rel == ".." or rel.startswith(".." + os.sep):
        raise ConfigError(f"'{value}' is not a file or folder inside your home folder")
    return rel


def decide_home(cfg, items, include):
    """Record a decision about home items. The latest decision wins."""
    home = cfg["home"]
    to, other = ("include", "exclude") if include else ("exclude", "include")
    for rel in [clean_home_item(i) for i in items]:
        home[other] = [x for x in home[other] if x.strip("/") != rel]
        if rel not in [x.strip("/") for x in home[to]]:
            home[to].append(rel)
    return validate_config(cfg)


def home_rules(cfg):
    """Gitignore lines, relative to home, for the home category."""
    def anchored(items):
        return ["/" + str(i).strip("/") for i in items]

    home = cfg.get("home", {})
    return (HOME_EXCLUDES + anchored(home.get("exclude", []))
            + ["!" + x for x in anchored(home.get("include", []))])


def category_rows(cfg):
    return [{"id": c, "enabled": bool(cfg["categories"].get(c, False)), "essential": c in ESSENTIAL_CATEGORIES,
             "label": CATEGORY_LABELS[c]} for c in CATEGORY_IDS]


def update_destination(cfg, name, enabled=None, profile=None, keep_changed_days=None, url=None, path=None):
    d = get_destination(cfg, name)
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if profile:
        d["profile"] = profile
    if keep_changed_days not in (None, ""):
        try:
            d["keep_changed_days"] = int(keep_changed_days)
        except (TypeError, ValueError):
            raise ConfigError("keep_changed_days must be a number")
    if url:
        d["url"] = str(url).rstrip("/")
    if path:
        d["path"] = str(path)
    validate_config(cfg)
    return d
