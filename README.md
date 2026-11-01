# 🍎 macOS Blueprint Setup, Maintenance, Channel-Aware CLI & GUI Suite

[![CI](https://github.com/AndyG-0/bushel/actions/workflows/ci.yml/badge.svg)](https://github.com/AndyG-0/bushel/actions/workflows/ci.yml)

A full-lifecycle **macOS provisioning, maintenance, and disk reclamation suite** featuring a **Unified Utility CLI**, **Local Web/Desktop GUI**, and **Interactive Terminal UI (TUI)** with 100% feature parity.

Use this suite to set up a **brand-new MacBook** from scratch with all major programming languages, shell customization (`oh-my-zsh`, `powerlevel10k`/`11k`, Nerd Fonts), VS Code + extensions, Podman, and optional desktop apps—and keep your Mac clean, updated, and synchronized across release channels (`stable`, `test`, `edge`).

> 👩‍💻 **For Developers & Contributors:** See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture details, adding new roles/packages, maintaining CLI/GUI parity, and running the test suite.

---

## 🚀 Getting Started (End Users)

### Option A: Brand-New MacBook Setup (Zero-to-Hero)
On a fresh MacBook, open **Terminal** and run:
```bash
git clone https://github.com/AndyG-0/bushel.git ~/workspaces/mac-os-setup
cd ~/workspaces/mac-os-setup

# Bootstrap Xcode CLT, Homebrew, Python, Ansible, install `bushel` to ~/.local/bin, AND run full Setup:
./scripts/bootstrap.sh --setup
```
*(If you only want to install the prerequisites and link `bushel` into `~/.local/bin/bushel` without running the full setup playbook yet, run `./scripts/bootstrap.sh`.)*

### Option B: Launch the Graphical User Interface (GUI)
Once bootstrapped, `bushel` is installed in `~/.local/bin/bushel` (on your `PATH`), so you can run it from anywhere:
```bash
bushel gui
# or from the repo root:
./bushel gui
# or:
make gui
```
Opens the local desktop/web dashboard (`http://127.0.0.1:8765`) with 6 tabs:
1. **📊 Overview & Status**: Shows whether the **last playbook run was a success or failure**, active release channel (`stable` / `test` / `edge`), installed blueprint counts, Homebrew auto-update status, SSD usage gauge, and 1-click playbook triggers.
2. **🛠️ Core Blueprint**: Live installation detection for Shell/Fonts, Programming Languages, Podman, VS Code & Extensions, and Core CLI tools, with targeted install buttons.
3. **🧩 Optional Installs**: Searchable catalog of optional apps (`iTerm2`, `kitty`, `Chrome`, `Claude`, `ChatGPT`, `LM Studio`, `Android Studio`, `Bruno`, `DB Browser for SQLite`, `Wireshark`, `CopyQ`, `Pearcleaner`, `IINA`, `GIMP`, `Mullvad VPN`, `Discord`, etc.) with live `[Installed]` badges and enable/disable toggles.
4. **🧹 Storage & Cleanup**: Category disk usage sizes, dry-run preview, 1-click safe cleanup, and interactive HTML storage report viewer.
5. **📡 Channels & Automation**: Switch release channels (`stable`, `test`, `edge`), control **Homebrew auto-update**, and configure the daily LaunchAgent scheduler (including **automatic GitHub pull & playbook rerun**).
6. **📜 Logs & Run History**: Historical playbook run ledger and full console log viewer.

### Option C: Launch the Interactive Terminal UI (TUI)
```bash
bushel
# or
make tui
```

---

## 📂 `~/.local` Standard Directory Hierarchy

All user-level binaries, state, logs, and reports managed by this suite follow the standard `~/.local` hierarchy:
- **`~/.local/bin`**: Executables on your `PATH` (including `bushel`, `code` CLI link, `pipx`/`uv` tools, etc.)
- **`~/.local/share/mac-os-setup/reports`**: Generated interactive HTML storage reports (`latest.html`)
- **`~/.local/state/mac-os-setup`**: Playbook run status (`status.json`), run history (`history.json`), and execution logs (`logs/`)
- **`~/.local/lib`**, **`~/.local/etc`**, **`~/.local/share/man`**: Standard user-local library, config, and manpage directories

---

## 💻 Utility CLI Reference (`bushel`)

Every feature in the GUI is available via the `bushel` CLI (add `--json` to any command for machine-readable JSON output):

```bash
# 1. Check Overall Status (Last Run Success/Fail, Channel, Brew Auto-Update, Schedule, Disk)
bushel status
bushel status --json

# 2. Manually Run the Playbook (Regular Execution)
bushel run                           # Run the full master playbook (site.yml: setup + cleanup + updates)
bushel run --pull                    # Sync active channel tag from GitHub first, then run site.yml
bushel run --dry-run                 # Preview full playbook run without making changes
bushel run --playbook cleanup        # Run a specific playbook (site, setup, cleanup, update, schedule)
bushel run --tags brew,vscode        # Run specific Ansible tags across the playbook

# 3. Initial Brand-New MacBook Blueprint Provisioning (setup.yml)
bushel setup                         # Run initial blueprint provisioning (core + enabled optional)
bushel setup --core                  # Run all core blueprint roles
bushel setup --shell                 # Oh My Zsh, Powerlevel10k/11k & Nerd Fonts only
bushel setup --languages             # All major programming languages only
bushel setup --vscode                # VS Code & blueprint extensions only
bushel setup --podman                # Podman container engine & alias only
bushel setup --optional              # Install enabled optional catalog apps only
bushel setup --dry-run               # Preview setup without making changes

# 3. Manage Optional Software Installs
bushel optional list                 # List all core & optional packages and install status
bushel optional enable iterm2 kitty  # Enable optional packages for installation
bushel optional disable kitty        # Disable optional packages
bushel optional install              # Install all currently enabled optional packages

# 4. Control Homebrew Auto-Update
# (Note: Brew packages are installed once with state: present; Brew manages upgrades)
bushel brew-autoupdate status
bushel brew-autoupdate enable --greedy --interval 86400
bushel brew-autoupdate disable

# 5. Manage Release Channels (stable, test, edge) & Sync from GitHub Pages
bushel channel status                # View current channel, target Git tag & Git state
bushel channel set edge              # Switch active channel to edge | test | stable
bushel channel sync                  # Fetch & checkout the active channel's target Git tag
bushel channel sync --rerun          # Sync channel tag AND automatically rerun setup playbook

# 6. Configure Scheduled Automation & GitHub Auto-Pull / Rerun
bushel schedule                      # View current daily schedule settings
bushel schedule --time 09:00 --auto-pull on --rerun on --cleanup on --updates on --reload
bushel schedule --unload             # Disable daily LaunchAgent

# 7. Safe Disk Cleanup & Interactive HTML Storage Report
bushel cleanup --dry-run             # Preview disk cleanup without deleting anything
bushel cleanup --report              # Execute cleanup and open HTML storage report
bushel --report                      # Generate and open HTML disk report only

# 8. Software Updates Across All Managers
bushel update all                    # Update Brew, MAS, Microsoft apps & Dev CLI tools
bushel update brew                   # Update Homebrew formulas & greedy casks
bushel --check-outdated              # Scan for outdated packages across all managers

# 9. View Playbook Execution Logs & Run History
bushel logs --history                # Table of past playbook runs (status, duration, channel)
bushel logs --last --tail 100        # View console output from the most recent run
bushel logs --run-id <RUN_ID>        # View console output for a specific run ID
```

---

## 📦 What Gets Installed (MacBook Blueprint)

### Core Blueprint (Installed by Default)

| Category | Included Components |
| :--- | :--- |
| **🐚 Shell & Fonts** | `oh-my-zsh`, `powerlevel10k` / `powerlevel11k` theme, `zsh-autosuggestions`, `zsh-syntax-highlighting`, modular `~/.zshrc.d/`, **Nerd Fonts** (`MesloLGS NF`, `FiraCode Nerd Font`, `Hack Nerd Font`) |
| **🐍 Python** | `python@3.15`, `uv` (Astral), `pipx` |
| **🟩 Node.js / TS** | `nvm` (`~/.nvm`), Node.js LTS, `pnpm`, `npm` |
| **🦀 Rust** | `rustup`, `cargo`, `rustc` (stable toolchain) |
| **🐹 Go** | `go` (Golang compiler & tools) |
| **☕ Java & JVM** | `sdkman` (`~/.sdkman`), `jenv`, `openjdk`, `gradle` |
| **🟣 .NET** | `dotnet` SDK & runtime (C# / F#) |
| **💎 Ruby** | `rbenv`, `ruby` |
| **🕊️ Swift** | Xcode CLT Swift + `swiftlint`, `swiftformat` |
| **⚙️ C / C++ & Lua** | `clang`, `cmake`, `autoconf`, `automake`, `libtool`, `pkgconf`, `lua` |
| **🐳 Containers** | `podman`, default Podman machine init, `alias docker="podman"` |
| **📘 VS Code** | `Visual Studio Code.app`, `code` CLI symlink, extensions: `ms-azuretools.vscode-containers`, `ms-python.debugpy`, `ms-python.python`, `ms-python.vscode-pylance`, `ms-python.vscode-python-envs` |
| **🔧 Core CLI** | `git`, `git-filter-repo`, `gh`, `ansible`, `ripgrep`, `jq`, `tree`, `gnupg`, `curl`, `ffmpeg`, `nmap`, `shellcheck`, `actionlint`, `mas`, `sqlite`, `libpq`, `coreutils`, `telnet`, `cliclick` |

### Optional Catalog (Toggleable via CLI & GUI)

| Category | Available Optional Packages |
| :--- | :--- |
| **💻 Terminals** | `iterm2`, `kitty` |
| **🌐 Browsers** | `google-chrome`, `chromium`, `tor-browser` |
| **🤖 AI & Assistants** | `claude`, `chatgpt`, `lm-studio`, `copilot-cli`, `claude-code-notifier` |
| **🛠️ Developer GUI** | `android-studio`, `bruno`, `db-browser-for-sqlite`, `wireshark`, `mitmproxy`, `godot-mono` |
| **🧰 System Utilities** | `copyq`, `pearcleaner`, `the-unarchiver`, `raspberry-pi-imager` |
| **🎬 Media & Design** | `iina`, `gimp` |
| **🔒 VPN & Remote** | `mullvad-vpn`, `openvpn-connect`, `realvnc-viewer`, `windows-app` |
| **💬 Communication** | `discord` |

---

## 🧹 What Gets Cleaned (Safe-Only by Default)

| Category | Reclaimed Targets | Safe Guardrails |
| :--- | :--- | :--- |
| **🗑️ Lume Residuals** | `~/.lume`, `~/Library/Caches/lume`, `~/Library/HTTPStorages/lume` | Purges leftover uninstalled Lume VM data |
| **🐳 Podman / Docker** | `podman system prune -a --volumes -f`, container cache dirs, `docker system prune` | Reclaims unused images, stopped containers, and dangling volumes |
| **🛠️ Xcode & Developer** | `~/Library/Developer/Xcode/DerivedData`, `CoreSimulator/Caches`, `xcrun simctl delete unavailable` | Recreates empty DerivedData; removes unavailable simulator runtimes |
| **📦 Package Managers** | `uv`, `pip`, `npm`, `pnpm`, `yarn`, `gradle`, `cargo`, `go`, `pre-commit`, `ms-playwright` | Cleans downloaded tarballs, package caches, and build caches |
| **🧹 Temporary Files** | `$TMPDIR` test artifacts (`pytest-*`, `*.xcresult`, `node-compile-cache`), `~/tmp` > 3 days | Ignores active Unix domain sockets and system locks |
| **🌐 App & Browser Caches** | `*-updater` caches, browser disk caches (Chrome, Edge, Chromium), Claude desktop web caches | Preserves user profiles, logins, cookies, and bookmarks |
| **📜 System Logs & Trash** | `~/.Trash`, `~/Library/Logs` & diagnostic reports older than 7 days | Preserves recent diagnostic logs |

---

## 📡 Release Channels (`stable`, `test`, `edge`)

The suite supports three release channels controlled via [`channels/channels.json`](channels/channels.json) published to GitHub Pages:
- **`stable`**: Production-verified tag recommended for daily workstations.
- **`test`**: Release-candidate tag for staging and pre-release verification.
- **`edge`**: Bleeding-edge tag tracking the newest features and catalog additions.

When **Scheduled GitHub Auto-Pull** (`schedule_auto_pull: true`) and **Auto-Rerun** (`schedule_rerun_playbook: true`) are enabled via the CLI or GUI, the daily LaunchAgent automatically queries `channels.json` on GitHub Pages, checks out the tag for your selected channel, and reruns the playbook.
