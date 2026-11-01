#!/usr/bin/env python3
"""
Blueprint & Optional Package Catalog Manager
Models the reference MacBook's installed core stack (Shell, Fonts, Languages, VS Code, Podman, CLI tools)
and optional software catalog, with live installation detection and configuration management.
"""

import os
import re
import shutil
import subprocess

CLI_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.dirname(CLI_DIR)
VARS_FILE = os.path.join(WORKSPACE_DIR, "group_vars", "all.yml")
HOME = os.path.expanduser("~")

# ==============================================================================
# Core Blueprint Items (Installed by default on a brand-new MacBook)
# ==============================================================================
CORE_BLUEPRINT_ITEMS = [
    # Shell & Fonts
    {
        "id": "homebrew",
        "category": "Core Foundation",
        "name": "Homebrew Package Manager",
        "description": "Primary macOS package manager (/opt/homebrew)",
        "check_type": "binary",
        "check_target": "brew",
        "tags": ["brew", "core"],
    },
    {
        "id": "oh-my-zsh",
        "category": "Shell & Prompt",
        "name": "Oh My Zsh Framework",
        "description": "Zsh configuration framework (~/.oh-my-zsh) with git, docker, kubectl plugins",
        "check_type": "path",
        "check_target": os.path.join(HOME, ".oh-my-zsh", "oh-my-zsh.sh"),
        "tags": ["shell", "zsh"],
    },
    {
        "id": "powerlevel10k",
        "category": "Shell & Prompt",
        "name": "Powerlevel10k / Powerlevel11k Theme",
        "description": "Fast, customizable Zsh prompt theme & ~/.p10k.zsh configuration",
        "check_type": "path",
        "check_target": os.path.join(HOME, ".oh-my-zsh", "custom", "themes", "powerlevel10k"),
        "tags": ["shell", "p10k"],
    },
    {
        "id": "zsh-plugins",
        "category": "Shell & Prompt",
        "name": "Zsh Autosuggestions & Syntax Highlighting",
        "description": "Custom Oh My Zsh plugins for interactive command completion & highlighting",
        "check_type": "path",
        "check_target": os.path.join(HOME, ".oh-my-zsh", "custom", "plugins", "zsh-autosuggestions"),
        "tags": ["shell", "zsh"],
    },
    {
        "id": "nerd-fonts",
        "category": "Shell & Prompt",
        "name": "Nerd Fonts (MesloLGS NF / FiraCode / Hack)",
        "description": "Patched developer & terminal icon fonts required for Powerlevel10k/11k",
        "check_type": "path",
        "check_target": os.path.join(HOME, "Library", "Fonts", "MesloLGS NF Regular.ttf"),
        "tags": ["fonts", "shell"],
    },
    # Major Languages
    {
        "id": "python",
        "category": "Programming Languages",
        "name": "Python 3 + Astral uv + pipx",
        "description": "Modern Python toolchain with uv and pipx package runners",
        "check_type": "binary",
        "check_target": "python3",
        "tags": ["languages"],
    },
    {
        "id": "node",
        "category": "Programming Languages",
        "name": "Node.js / TypeScript (NVM + pnpm + npm)",
        "description": "Node Version Manager (~/.nvm), Node LTS/Current, and pnpm",
        "check_type": "any_path_or_bin",
        "check_target": ["node", "pnpm", os.path.join(HOME, ".nvm")],
        "tags": ["languages"],
    },
    {
        "id": "rust",
        "category": "Programming Languages",
        "name": "Rust (rustup + cargo + rustc)",
        "description": "Rust language toolchain and Cargo package manager (~/.cargo)",
        "check_type": "any_path_or_bin",
        "check_target": ["rustc", "cargo", os.path.join(HOME, ".cargo", "bin", "rustc")],
        "tags": ["languages"],
    },
    {
        "id": "go",
        "category": "Programming Languages",
        "name": "Go (Golang)",
        "description": "Go programming language compiler and tools",
        "check_type": "binary",
        "check_target": "go",
        "tags": ["languages"],
    },
    {
        "id": "java",
        "category": "Programming Languages",
        "name": "Java & JVM (SDKMAN + jenv + OpenJDK + Gradle)",
        "description": "Java JDK toolchain, SDKMAN (~/.sdkman), jenv, and Gradle build tool",
        "check_type": "any_path_or_bin",
        "check_target": ["java", "jenv", os.path.join(HOME, ".sdkman")],
        "tags": ["languages"],
    },
    {
        "id": "dotnet",
        "category": "Programming Languages",
        "name": ".NET SDK (C# / F#)",
        "description": "Cross-platform Microsoft .NET SDK and runtime",
        "check_type": "binary",
        "check_target": "dotnet",
        "tags": ["languages"],
    },
    {
        "id": "ruby",
        "category": "Programming Languages",
        "name": "Ruby & rbenv",
        "description": "Ruby language runtime and version manager",
        "check_type": "binary",
        "check_target": "ruby",
        "tags": ["languages"],
    },
    {
        "id": "swift",
        "category": "Programming Languages",
        "name": "Swift + SwiftLint + SwiftFormat",
        "description": "Apple Swift toolchain, linter, and code formatter",
        "check_type": "any_path_or_bin",
        "check_target": ["swiftlint", "swiftformat", "swift"],
        "tags": ["languages"],
    },
    {
        "id": "c-cpp",
        "category": "Programming Languages",
        "name": "C / C++ Build Suite (Clang, CMake, Autotools, pkgconf)",
        "description": "Native compilation tools: clang, autoconf, automake, libtool, pkgconf, cmake",
        "check_type": "any_path_or_bin",
        "check_target": ["clang", "autoconf", "automake", "pkgconf"],
        "tags": ["languages"],
    },
    {
        "id": "lua",
        "category": "Programming Languages",
        "name": "Lua",
        "description": "Lightweight scripting language used for Neovim/CLI tooling",
        "check_type": "binary",
        "check_target": "lua",
        "tags": ["languages"],
    },
    # Containers
    {
        "id": "podman",
        "category": "Containers & Virtualization",
        "name": "Podman Container Engine",
        "description": "Rootless container engine with docker=podman alias and VM support",
        "check_type": "any_path_or_bin",
        "check_target": ["podman", "/opt/podman/bin/podman"],
        "tags": ["podman", "containers"],
    },
    # IDEs & Extensions
    {
        "id": "vscode",
        "category": "IDEs & Editors",
        "name": "Visual Studio Code + Blueprint Extensions",
        "description": "VS Code IDE with Python, Pylance, Debugpy, Python Envs, and Containers extensions",
        "check_type": "path",
        "check_target": "/Applications/Visual Studio Code.app",
        "tags": ["vscode", "ide"],
    },
    # Core CLI Utilities
    {
        "id": "core-cli",
        "category": "Core CLI Tools",
        "name": "Developer CLI Suite (git, gh, ripgrep, ffmpeg, gnupg, shellcheck, actionlint, mas)",
        "description": "Essential command-line utilities installed via Homebrew",
        "check_type": "any_path_or_bin",
        "check_target": ["git", "gh", "rg", "shellcheck", "actionlint", "ffmpeg"],
        "tags": ["brew", "core"],
    },
]

# ==============================================================================
# Optional Software Catalog (Toggleable via CLI & GUI)
# ==============================================================================
OPTIONAL_CATALOG_ITEMS = [
    # Terminals
    {
        "id": "iterm2",
        "category": "Terminals",
        "name": "iTerm2",
        "description": "Feature-rich macOS terminal emulator replacement",
        "cask": "iterm2",
        "app_path": "/Applications/iTerm.app",
    },
    {
        "id": "kitty",
        "category": "Terminals",
        "name": "kitty",
        "description": "Fast, GPU-accelerated terminal emulator",
        "cask": "kitty",
        "app_path": "/Applications/kitty.app",
    },
    # Browsers
    {
        "id": "google-chrome",
        "category": "Browsers",
        "name": "Google Chrome",
        "description": "Google Chrome web browser",
        "cask": "google-chrome",
        "app_path": "/Applications/Google Chrome.app",
    },
    {
        "id": "chromium",
        "category": "Browsers",
        "name": "Chromium",
        "description": "Open-source Chromium browser",
        "cask": "chromium",
        "app_path": "/Applications/Chromium.app",
    },
    {
        "id": "tor-browser",
        "category": "Browsers",
        "name": "Tor Browser",
        "description": "Privacy-focused web browser routed over the Tor network",
        "cask": "tor-browser",
        "app_path": "/Applications/Tor Browser.app",
    },
    # AI & Coding Assistants
    {
        "id": "claude",
        "category": "AI & Assistants",
        "name": "Claude Desktop",
        "description": "Anthropic Claude desktop application",
        "cask": "claude",
        "app_path": "/Applications/Claude.app",
    },
    {
        "id": "chatgpt",
        "category": "AI & Assistants",
        "name": "ChatGPT Desktop",
        "description": "OpenAI ChatGPT native macOS app",
        "cask": "chatgpt",
        "app_path": "/Applications/ChatGPT.app",
    },
    {
        "id": "lm-studio",
        "category": "AI & Assistants",
        "name": "LM Studio",
        "description": "Discover, download, and run local LLMs on Apple Silicon",
        "cask": "lm-studio",
        "app_path": "/Applications/LM Studio.app",
    },
    {
        "id": "copilot-cli",
        "category": "AI & Assistants",
        "name": "GitHub Copilot CLI",
        "description": "GitHub Copilot terminal assistant cask",
        "cask": "copilot-cli",
        "binary": "github-copilot-cli",
    },
    {
        "id": "claude-code-notifier",
        "category": "AI & Assistants",
        "name": "Claude Code Notifier",
        "description": "Menu bar notification helper for Claude Code",
        "cask": "claude-code-notifier",
        "app_path": "/Applications/Claude Code Notifier.app",
    },
    # Developer GUI Tools
    {
        "id": "android-studio",
        "category": "Developer GUI Tools",
        "name": "Android Studio",
        "description": "Official IDE for Android app development and emulators",
        "cask": "android-studio",
        "app_path": "/Applications/Android Studio.app",
    },
    {
        "id": "bruno",
        "category": "Developer GUI Tools",
        "name": "Bruno API Client",
        "description": "Fast, Git-friendly open-source API client",
        "cask": "bruno",
        "app_path": "/Applications/Bruno.app",
    },
    {
        "id": "db-browser-for-sqlite",
        "category": "Developer GUI Tools",
        "name": "DB Browser for SQLite",
        "description": "Visual tool to create, design, and edit SQLite database files",
        "cask": "db-browser-for-sqlite",
        "app_path": "/Applications/DB Browser for SQLite.app",
    },
    {
        "id": "wireshark",
        "category": "Developer GUI Tools",
        "name": "Wireshark",
        "description": "Network protocol analyzer and packet capture utility",
        "cask": "wireshark",
        "app_path": "/Applications/Wireshark.app",
    },
    {
        "id": "mitmproxy",
        "category": "Developer GUI Tools",
        "name": "mitmproxy",
        "description": "Interactive TLS-capable intercepting HTTP proxy",
        "cask": "mitmproxy",
        "binary": "mitmproxy",
    },
    {
        "id": "godot-mono",
        "category": "Developer GUI Tools",
        "name": "Godot Engine (Mono / C#)",
        "description": "2D and 3D cross-platform game engine with C# support",
        "cask": "godot-mono",
        "app_path": "/Applications/Godot_mono.app",
    },
    # Productivity & Utilities
    {
        "id": "copyq",
        "category": "System Utilities",
        "name": "CopyQ Clipboard Manager",
        "description": "Advanced clipboard manager with searchable history and scripting",
        "cask": "copyq",
        "app_path": "/Applications/CopyQ.app",
    },
    {
        "id": "pearcleaner",
        "category": "System Utilities",
        "name": "Pearcleaner",
        "description": "Open-source macOS app cleaner and leftover file remover",
        "cask": "pearcleaner",
        "app_path": "/Applications/Pearcleaner.app",
    },
    {
        "id": "the-unarchiver",
        "category": "System Utilities",
        "name": "The Unarchiver",
        "description": "Archive unpacker supporting RAR, 7z, tar, gzip, and zip",
        "cask": "the-unarchiver",
        "app_path": "/Applications/The Unarchiver.app",
    },
    {
        "id": "iina",
        "category": "Media & Design",
        "name": "IINA Media Player",
        "description": "Modern macOS media player based on mpv",
        "cask": "iina",
        "app_path": "/Applications/IINA.app",
    },
    {
        "id": "gimp",
        "category": "Media & Design",
        "name": "GIMP",
        "description": "GNU Image Manipulation Program",
        "cask": "gimp",
        "app_path": "/Applications/GIMP.app",
    },
    {
        "id": "raspberry-pi-imager",
        "category": "System Utilities",
        "name": "Raspberry Pi Imager",
        "description": "Imaging utility for SD cards and embedded OS images",
        "cask": "raspberry-pi-imager",
        "app_path": "/Applications/Raspberry Pi Imager.app",
    },
    # VPN, Networking & Remote
    {
        "id": "mullvad-vpn",
        "category": "VPN & Remote Access",
        "name": "Mullvad VPN",
        "description": "Privacy-focused WireGuard/OpenVPN client",
        "cask": "mullvad-vpn",
        "app_path": "/Applications/Mullvad VPN.app",
    },
    {
        "id": "openvpn-connect",
        "category": "VPN & Remote Access",
        "name": "OpenVPN Connect",
        "description": "Official OpenVPN client for macOS",
        "cask": "openvpn-connect",
        "app_path": "/Applications/OpenVPN Connect.app",
    },
    {
        "id": "realvnc-viewer",
        "category": "VPN & Remote Access",
        "name": "VNC Viewer",
        "description": "Remote desktop VNC client",
        "cask": "realvnc-viewer",
        "app_path": "/Applications/VNC Viewer.app",
    },
    {
        "id": "windows-app",
        "category": "VPN & Remote Access",
        "name": "Windows App (Microsoft Remote Desktop)",
        "description": "Connect to Windows PCs, Azure Virtual Desktop, and Windows 365",
        "cask": "windows-app",
        "app_path": "/Applications/Windows App.app",
    },
    # Communication
    {
        "id": "discord",
        "category": "Communication",
        "name": "Discord",
        "description": "Voice, video, and text chat app",
        "cask": "discord",
        "app_path": "/Applications/Discord.app",
    },
]


def _get_installed_casks():
    """Return set of installed Homebrew casks (fast query)."""
    try:
        res = subprocess.run(
            ["brew", "list", "--cask"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            return set(res.stdout.split())
    except Exception:
        pass
    return set()


def _which_extended(binary_name):
    """Check PATH and common macOS/Homebrew/Podman locations for a binary."""
    if shutil.which(binary_name):
        return True
    extra_dirs = [
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/opt/podman/bin",
        "/usr/local/bin",
        os.path.join(HOME, ".cargo", "bin"),
        os.path.join(HOME, ".local", "bin"),
    ]
    for d in extra_dirs:
        if os.path.exists(os.path.join(d, binary_name)):
            return True
    return False


def is_core_item_installed(item):
    """Detect whether a Core Blueprint item is currently installed on the system."""
    ctype = item.get("check_type")
    target = item.get("check_target")
    if ctype == "binary":
        return _which_extended(target)
    if ctype == "path":
        return os.path.exists(target)
    if ctype == "any_path_or_bin":
        for t in target:
            if os.path.isabs(t) and os.path.exists(t):
                return True
            if not os.path.isabs(t) and _which_extended(t):
                return True
        return False
    return False


def is_optional_item_installed(item, installed_casks=None):
    """Detect whether an Optional Catalog item is currently installed."""
    app_path = item.get("app_path")
    if app_path and os.path.exists(app_path):
        return True
    binary = item.get("binary")
    if binary and _which_extended(binary):
        return True
    cask = item.get("cask")
    if cask and installed_casks is not None and cask in installed_casks:
        return True
    return False


def get_enabled_optional_ids(vars_file=None):
    """Read optional_packages_enabled list from group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    if not os.path.exists(target_file):
        return []
    try:
        with open(target_file, "r", encoding="utf-8") as f:
            lines = f.readlines()

        enabled = []
        in_block = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("optional_packages_enabled:"):
                in_block = True
                if stripped.endswith("[]"):
                    return []
                continue
            if in_block:
                if stripped.startswith("- "):
                    val = stripped[2:].split("#")[0].strip().strip('"').strip("'")
                    if val:
                        enabled.append(val)
                elif stripped and not stripped.startswith("#"):
                    break
        return enabled
    except Exception:
        return []


def set_enabled_optional_ids(enabled_ids, vars_file=None):
    """Persist optional_packages_enabled list in group_vars/all.yml."""
    target_file = vars_file or VARS_FILE
    if not os.path.exists(target_file):
        return False

    clean_ids = list(dict.fromkeys(str(x).strip() for x in enabled_ids if str(x).strip()))
    with open(target_file, "r", encoding="utf-8") as f:
        lines = f.readlines()

    new_lines = []
    in_block = False
    replaced = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("optional_packages_enabled:"):
            in_block = True
            replaced = True
            if clean_ids:
                new_lines.append("optional_packages_enabled:\n")
                for pkg_id in clean_ids:
                    new_lines.append(f"  - {pkg_id}\n")
            else:
                new_lines.append("optional_packages_enabled: []\n")
            continue

        if in_block:
            if stripped.startswith("- "):
                continue
            else:
                in_block = False

        new_lines.append(line)

    if not replaced:
        new_lines.append("\noptional_packages_enabled:\n")
        for pkg_id in clean_ids:
            new_lines.append(f"  - {pkg_id}\n")

    with open(target_file, "w", encoding="utf-8") as f:
        f.writelines(new_lines)
    return True


def set_optional_package_enabled(pkg_id, enabled=True, vars_file=None):
    """Enable or disable a single optional package ID in group_vars/all.yml."""
    valid_ids = {item["id"] for item in OPTIONAL_CATALOG_ITEMS}
    if pkg_id not in valid_ids:
        raise ValueError(f"Unknown optional package ID: '{pkg_id}'")

    current = get_enabled_optional_ids(vars_file=vars_file)
    if enabled and pkg_id not in current:
        current.append(pkg_id)
    elif not enabled and pkg_id in current:
        current = [x for x in current if x != pkg_id]

    set_enabled_optional_ids(current, vars_file=vars_file)
    return current


def get_vscode_extensions_status():
    """Return list of blueprint VS Code extensions and whether each is installed."""
    code_bin = "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
    if not os.path.exists(code_bin):
        code_bin = shutil.which("code")

    installed = set()
    if code_bin:
        try:
            res = subprocess.run(
                [code_bin, "--list-extensions"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0:
                installed = {line.strip().lower() for line in res.stdout.splitlines() if line.strip()}
        except Exception:
            pass

    blueprint_exts = [
        "ms-azuretools.vscode-containers",
        "ms-python.debugpy",
        "ms-python.python",
        "ms-python.vscode-pylance",
        "ms-python.vscode-python-envs",
    ]
    return [
        {"id": ext, "installed": ext.lower() in installed}
        for ext in blueprint_exts
    ]


def get_full_catalog_summary(vars_file=None):
    """Return full status of Core Blueprint items, VS Code extensions, and Optional Catalog items."""
    installed_casks = _get_installed_casks()
    enabled_optional = set(get_enabled_optional_ids(vars_file=vars_file))

    core_list = []
    for item in CORE_BLUEPRINT_ITEMS:
        entry = dict(item)
        entry["installed"] = is_core_item_installed(item)
        core_list.append(entry)

    optional_list = []
    for item in OPTIONAL_CATALOG_ITEMS:
        entry = dict(item)
        entry["installed"] = is_optional_item_installed(item, installed_casks=installed_casks)
        entry["enabled"] = item["id"] in enabled_optional
        optional_list.append(entry)

    vscode_exts = get_vscode_extensions_status()

    return {
        "core": core_list,
        "core_installed_count": sum(1 for x in core_list if x["installed"]),
        "core_total_count": len(core_list),
        "optional": optional_list,
        "optional_installed_count": sum(1 for x in optional_list if x["installed"]),
        "optional_enabled_count": sum(1 for x in optional_list if x["enabled"]),
        "optional_total_count": len(optional_list),
        "vscode_extensions": vscode_exts,
    }
