# 🍎 Bushel — macOS Blueprint Setup, Maintenance, Channel-Aware CLI & GUI Suite

[![CI](https://github.com/AndyG-0/bushel/actions/workflows/ci.yml/badge.svg)](https://github.com/AndyG-0/bushel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Docs:** [Restoring a backup](docs/RESTORE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

A full-lifecycle **macOS provisioning, maintenance, and disk reclamation suite** featuring a **Unified Utility CLI**, **Local Web/Desktop GUI**, and **Interactive Terminal UI (TUI)** with 100% feature parity.

Use this suite to set up a **brand-new MacBook** from scratch with all major programming languages, shell customization (`oh-my-zsh`, `powerlevel10k`/`11k`, Nerd Fonts), VS Code + extensions, Podman, and optional desktop apps—and keep your Mac clean, updated, and synchronized across release channels (`stable`, `test`, `edge`).

> 👩‍💻 **For Developers & Contributors:** See [CONTRIBUTING.md](CONTRIBUTING.md) for architecture details, isolated local development vs. global channel installs, adding new roles/packages, maintaining CLI/GUI parity, and running the test suite.

---

## 🚀 Getting Started (End Users)

### Option A: One-Line Bootstrap from GitHub Pages (Non-Destructive by Default)
On any MacBook, open **Terminal** and run:
```bash
# Install prerequisites (Xcode CLT, Brew, Git, Python, Ansible) and install global `bushel` (stable channel):
curl -fsSL https://andyg-0.github.io/bushel/bootstrap.sh | bash

# Or bootstrap a specific channel (stable, test, edge) and optionally run full setup immediately:
curl -fsSL https://andyg-0.github.io/bushel/bootstrap.sh | bash -s -- --channel stable --setup
```
Run it from an administrator account. If Homebrew is missing, its installer asks for your Mac login password and for Return. The install adds `~/.local/bin` to PATH in `~/.zprofile` (or your bash profile): open a new Terminal window afterwards, or run the `export PATH=…` line it prints.

### Option B: Clone for Local Development & Isolated Testing
```bash
git clone https://github.com/AndyG-0/bushel.git ~/workspaces/bushel
cd ~/workspaces/bushel

# Test locally in complete isolation (uses ~/workspaces/bushel/.bushel/ without touching ~/.local/bin/bushel):
./bushel status
./bushel gui

# Or sync your local workspace into the global channel installation (~/.local/share/bushel/channels/<channel>):
./scripts/bootstrap.sh
```

### Option C: Launch the Graphical User Interface (GUI)
Once bootstrapped, `bushel` is installed as a standalone launcher in `~/.local/bin/bushel` (dispatched to `~/.local/share/bushel/channels/<channel>`), while `./bushel` in a repo checkout runs in isolated local mode:
```bash
bushel gui          # Global day-to-day installation
./bushel gui        # Local isolated repository test mode
make gui
```
Opens the local desktop/web dashboard (`http://127.0.0.1:8765`) with 7 tabs. Every playbook started from the GUI opens a **live run drawer** that streams the Ansible output as it runs (and re-attaches if you reload the page mid-run):
1. **📊 Overview & Status**: Shows whether the **last playbook run was a success or failure**, active release channel (`stable` / `test` / `edge`), installed blueprint counts, Homebrew auto-update and scheduler status, SSD usage gauge, and 1-click playbook triggers.
2. **🔄 Upgrades**: Pick individual upgrade targets (Homebrew, Mac App Store, Microsoft AutoUpdate, pipx, uv, Node globals, gh extensions, macOS system updates), dry-run or upgrade them, and scan for outdated software per manager.
3. **🛠️ Core Blueprint**: Live installation detection for Shell/Fonts, Programming Languages, Podman, VS Code & Extensions, and Core CLI tools; select individual items to provision or dry-run, use presets, or run the full `setup.yml`.
4. **🧩 Optional Installs**: Searchable catalog of optional apps (`iTerm2`, `kitty`, `Chrome`, `Claude`, `ChatGPT`, `LM Studio`, `Android Studio`, `Bruno`, `DB Browser for SQLite`, `Wireshark`, `CopyQ`, `Pearcleaner`, `IINA`, `GIMP`, `Mullvad VPN`, `Discord`, etc.) with live `[Installed]` badges, enable/disable toggles, bulk enable/disable of the filtered list, and dry-run install.
5. **🧹 Storage & Cleanup**: Category disk usage sizes (with rescan), dry-run preview, 1-click safe cleanup, and HTML storage report generation.
6. **📡 Channels & Automation**: Switch release channels (`stable`, `test`, `edge`) with dry-run or real sync, control **Homebrew auto-update**, configure the daily LaunchAgent scheduler (including **automatic GitHub pull & playbook rerun**), and view the scheduled daemon log.
7. **📜 Logs & Run History**: Run any playbook with custom tags / pull-first / dry-run, browse the historical run ledger, watch in-progress runs live, and view full console logs.

### Option D: Launch the Interactive Terminal UI (TUI)
```bash
bushel              # or: bushel tui
# or locally in repo:
./bushel            # or: ./bushel tui
```
Opens the interactive Curses TUI with CLI & GUI feature parity across 7 screens:
0. **`[0]` 📊 Overview & Status** (`bushel status`): The same KPI cards as the GUI overview (last run, channel/tag, core & optional counts, Homebrew auto-update, scheduler, disk usage bar), with hotkeys to refresh, sync the channel or run a custom playbook.
1. **`[1]` 🔄 Upgrades & Software Maintenance** (`bushel update`): Toggle upgrade targets, run upgrades, dry-run preview, or scan outdated software.
2. **`[2]` 🧹 Storage & Safe Disk Reclamation** (`bushel cleanup`): Toggle cache/container/Xcode categories, rescan sizes (`Z`), clean selected, dry-run preview, or generate & open the HTML report.
3. **`[3]` 🛠️ Core Blueprint Setup & Provisioning** (`bushel setup`): Inspect live installation status of all core blueprint components & VS Code extensions, provision selected items, dry-run, or run role presets (`--core`, `--shell`, `--languages`, `--vscode`, `--podman`, `--optional`).
4. **`[4]` 🧩 Optional Software Catalog** (`bushel optional`): Search/filter optional apps, enable/disable packages in your settings (`~/.config/bushel/settings.yml`), and install (or dry-run install) enabled apps.
5. **`[5]` 📡 Release Channels, Brew Auto-Update & Scheduler** (`bushel channel`, `bushel brew-autoupdate`, `bushel schedule`): Switch between `stable`/`test`/`edge`, sync GitHub tags (with optional setup rerun or dry-run), configure Homebrew auto-update (`--greedy`, interval, cache prune, native tap), and manage the daily LaunchAgent scheduler (including GitHub auto-pull and auto-rerun toggles).
6. **`[6]` 📜 Playbook Execution Logs, Run History & Manual Run** (`bushel logs`, `bushel run`): Browse historical playbook runs, inspect execution logs, or trigger `site.yml` / custom playbooks (`--pull`, `--dry-run`, `--tags`).

---

## 📂 `~/.local` Standard Directory Hierarchy & Isolation

All user-level binaries, channel installations, state, logs, and reports follow the standard `~/.local` hierarchy, keeping your global day-to-day `bushel` installation completely isolated from any local git repository checkout:
- **`~/.local/bin/bushel`**: Standalone global CLI launcher (never symlinked to a dev working tree)
- **`~/.local/share/bushel/channels/<channel>`**: Isolated channel installations (`stable`, `test`, `edge`) and `~/.local/share/bushel/active_channel`
- **`~/.local/share/bushel/reports`**: Generated interactive HTML storage reports (`latest.html`) for global runs
- **`~/.local/state/bushel`**: Playbook run status (`status.json`), run history (`history.json`), and execution logs (`logs/`) for global runs
- **`<repo>/.bushel/{state,reports}`**: Isolated state, logs, and reports when testing `./bushel` inside a local development checkout
- **`~/.local/lib`**, **`~/.local/etc`**, **`~/.local/share/man`**: Standard user-local library, config, and manpage directories

---

## 💻 Utility CLI Reference (`bushel`)

The TUI (`bushel`), the GUI (`bushel gui`) and the plain CLI share one action layer (`cli/actions.py`, `cli/schedule_manager.py`), so every operation behaves the same everywhere. The CLI is safe to use in scripts:

| | |
|---|---|
| **Output modes** | `--json` (machine-readable), `--plain` (tab-separated, no emoji, one record per line), or the human default. Plain is picked automatically when stdout is not a terminal. `BUSHEL_OUTPUT=json\|plain\|human` sets the default. `-q` suppresses informational messages. Flags work before or after the subcommand (`bushel --json status` == `bushel status --json`). |
| **Streams** | Data goes to stdout; progress messages, warnings and errors go to stderr. |
| **Exit codes** | `0` success, `1` playbook/command failure, `2` usage or validation error (unknown command, bad target, channel, time or package id), `3` environment error (e.g. `ansible-playbook` missing). `130` on Ctrl-C. |
| **TUI** | `bushel` with no arguments starts the TUI only when attached to a terminal; otherwise it prints usage to stderr and exits `2`. |

```bash
# 1. Check Overall Status (Last Run Success/Fail, Channel, Brew Auto-Update, Schedule, Disk)
bushel status
bushel status --json | jq .last_run.success
bushel status --plain                # key<TAB>value lines

# 2. Manually Run a Playbook
bushel run                           # Run the full master playbook (site.yml: setup + cleanup + updates)
bushel run --pull                    # Sync active channel tag from GitHub first, then run site.yml
bushel run --dry-run                 # Preview full playbook run without making changes
bushel run --playbook cleanup        # Run a specific playbook (site, setup, cleanup, update, schedule)
bushel run --tags brew,vscode        # Run specific Ansible tags across the playbook

# 3. Brand-New MacBook Blueprint Provisioning (setup.yml)
bushel blueprint                     # List core blueprint items & VS Code extension status
bushel setup                         # Run initial blueprint provisioning (core + enabled optional)
bushel setup --core                  # Run all core blueprint roles
bushel setup --shell                 # Oh My Zsh, Powerlevel10k/11k & Nerd Fonts only
bushel setup --languages             # All major programming languages only
bushel setup --vscode                # VS Code & blueprint extensions only
bushel setup --podman                # Podman container engine & alias only
bushel setup --optional              # Install enabled optional catalog apps only
bushel setup --item shell --item vscode  # Provision individual core blueprint items
bushel setup --dry-run               # Preview setup without making changes

# 4. Manage Optional Software Installs
bushel optional list                 # List all core & optional packages and install status
bushel optional enable iterm2 kitty  # Enable optional packages for installation
bushel optional disable kitty        # Disable optional packages
bushel optional enable --all --filter terminal   # Bulk-enable every package matching a filter
bushel optional disable --all        # Disable every optional package
bushel optional install [--dry-run]  # Install all currently enabled optional packages

# 5. Control Homebrew Auto-Update
# (Note: Brew packages are installed once with state: present; Brew manages upgrades)
bushel brew-autoupdate status
bushel brew-autoupdate enable --greedy --interval 86400
bushel brew-autoupdate disable

# 6. Manage Release Channels (stable, test, edge) & Sync from GitHub Pages
bushel channel status                # View current channel, target Git tag & Git state
bushel channel list                  # List available channels
bushel channel set edge              # Switch active channel to edge | test | stable
bushel channel sync [--dry-run]      # Fetch & checkout the active channel's target Git tag
bushel channel sync --rerun          # Sync channel tag AND automatically rerun setup playbook

# 7. Configure Scheduled Automation & GitHub Auto-Pull / Rerun
bushel schedule                      # View current daily schedule settings
bushel schedule --time 09:00 --auto-pull on --rerun on --cleanup on --updates on --reload
bushel schedule --show-log --lines 50   # Tail the scheduled daemon log
bushel schedule --unload             # Disable daily LaunchAgent

# 8. Safe Disk Cleanup & Interactive HTML Storage Report
bushel storage                       # List cleanup categories (tags) with current sizes
bushel cleanup --dry-run             # Preview disk cleanup without deleting anything
bushel cleanup -c xcode -c tmp       # Clean only selected categories
bushel cleanup --report              # Execute cleanup and open HTML storage report
bushel report [--open]               # Generate (and optionally open) the HTML disk report

# 9. Software Updates Across All Managers
bushel update --list-targets         # brew mas msupdate pipx uv node gh system (+ aliases)
bushel update                        # Default targets (everything except macOS system updates)
bushel update brew mas --dry-run     # Upgrade several targets at once
bushel update all                    # Update Brew, MAS, Microsoft apps & Dev CLI tools
bushel outdated --json               # Scan for outdated packages across all managers

# 10. Playbook Execution Logs, Run History & Live Tailing
bushel logs --history                # Table of past playbook runs (status, duration, channel)
bushel logs --last --tail 100        # View console output from the most recent run
bushel logs --run-id <RUN_ID>        # View console output for a specific run ID
bushel logs --follow                 # Stream the latest run's log until it finishes
bushel runs active --json            # Runs currently in progress (e.g. started from the GUI)

# 11. Targeted Backup & Restore (see "Backup & Restore" below)
bushel backup                        # Status: destinations, schedule, last run, what's due
bushel backup setup                  # Guided first-time setup (also TUI [7] → [U] and the GUI wizard)
bushel backup dest add nas --type smb --url smb://<host>/<share>/Bushel
bushel backup secrets set-passphrase # Encrypts SSH/GPG keys, cloud creds & .env files (stored in Keychain)
bushel backup schedule install       # Daily by default, with catch-up for missed runs
bushel backup run [--dry-run]        # Back up now to every enabled destination
bushel backup audit                  # Pre-migration readiness (unpushed/dirty repos, manual apps, sizes)
bushel restore --from nas --dry-run  # Restore plan on a new Mac (drop --dry-run to apply)
```

---

## 💾 Backup & Restore (Targeted, Reinstall-First)

Bushel backs up **what can't be reinstalled** and records **what can**, so a new Mac is rebuilt from this repo plus a small backup instead of a full disk image.

| Category | What's saved | How it comes back |
|---|---|---|
| `inventory` | Brewfile (brews, casks, Mac App Store, VS Code), pipx/uv/npm globals, LaunchAgents, crontab, **macOS settings** (Dock, Finder, keyboard, screen timeouts, default browser, Terminal profiles), Bushel's own backup settings, a **manual apps** report | Reinstalled (`brew bundle`, `code --install-extension`, …) |
| `dotfiles` | Shell, git, vim and similar configs | Copied back |
| `app_configs` | App settings only (VS Code user settings, terminal, CLI tools, preference domains), never caches | Copied back / `defaults import` |
| `secrets` | SSH & GPG keys, cloud credentials, VPN profiles, `.env` files, in an **AES-256 encrypted disk image** | Unlocked with your passphrase; permissions restored |
| `user_data` | Pictures, Music, Movies (Desktop/Documents skipped when iCloud syncs them) | Copied back |
| `workspaces` | Your code, **without** dependency/build folders | Copied back; reinstall dependencies as usual |
| `shell_history` | Shell history files | Copied back |
| `home` | Everything else in your home folder, minus what can be downloaded again (caches, toolchains, emulators, models) | Copied back |

**Quick start:** run the setup wizard. It walks through destination (with a live test), what to back up, the secrets passphrase, the schedule and a first backup, and shows a checklist of what is still missing.
- CLI: `bushel backup setup` (interactive), or scripted:
  `bushel backup setup -y --dest-type smb --url smb://<host>/<share>/Bushel --test --passphrase-stdin --run full`
- TUI: screen **[7]** → **[U] Setup Wizard** (same prompts as the CLI).
- GUI: **💾 Backup & Restore → 🧭 Set Up Backups** (opens automatically until there is a destination, and goes away once setup is complete; **Destinations → Run the setup wizard again** brings it back).
- `bushel backup setup --status` prints the checklist (exit code 1 while incomplete). If the destination already holds a backup for some machine, the wizard says so and points you at restore instead.
- Scheduled runs use the installed `~/.local/bin/bushel` when its active channel includes backup support, otherwise the checkout that installed the schedule.

**Network volumes:** the first time Bushel uses a NAS, macOS may ask to let Python (or your terminal) access files on a network volume. Choose **Allow**; scheduled runs may ask separately. If you denied it, use **System Settings → Privacy & Security → Files & Folders → Network Volumes**. A Python upgrade can make macOS ask again.

**Configuration** lives outside the repo in `~/.config/bushel/` (override with `BUSHEL_CONFIG_DIR`):
- `backup.toml`: destinations, schedule, categories, workspace roots, extra paths (`bushel backup config edit`).
- `backup-excludes`: gitignore-style list of well-known dependency folders (`node_modules/`, `.venv/`, `target/`, `DerivedData/`, …), pre-filled and editable (`bushel backup excludes add|remove|reset`).

**Would a restore work?** `bushel doctor` opens the latest encrypted bundle, restores a sample of files into a temporary folder and compares them, and checks the schedule, unreadable locations, free space, unpushed repositories, whether git signs commits with your GPG key and GitHub has it, and more. It changes nothing. Exit code 0 is ok, 1 warnings, 2 problems. `--quick` skips what needs the destination; `--json` lists everything. (`bushel status` only shows what was recorded.)

A notification appears when a scheduled backup fails, is incomplete or is overdue, at most once a day per problem. Turn it off with `bushel doctor --no-alerts`.

**The rest of home** (`bushel backup home`): a new folder in your home is backed up without having to list it. A top-level item over 1 GB that you haven't decided about is not copied; `bushel backup status` lists it until you run `bushel backup home include <item>` or `exclude <item>`. `bushel backup home scan` shows the size and copies nothing. `Library` is not part of it; app settings come from `app_configs`. Tokens, credential files and small private files in dot folders go to the encrypted bundle. New configurations start with this on; existing ones keep it off until `bushel backup home enable`.

**Databases:** SQLite files in use are copied as a consistent snapshot. A server's data folder (Postgres, MySQL) copied while the server runs may not restore; write a dump first with a command in `backup.toml`:

```toml
[hooks]
pre_backup = ["docker exec db pg_dumpall -U postgres > ~/docker/dump.sql"]
```

Hooks run before every backup. If one fails, the rest is still backed up and the run is marked partial.

**Smart workspace backup** (each switch can be toggled with `bushel backup workspaces`):
- Dependency folders from `backup-excludes` are skipped.
- Each repository's `.gitignore` is honored (`--gitignore on|off`). On leaves out ignored data such as local databases, uploads and logs, which git can't bring back. Off includes it and can be much larger; use a `.bushelignore` for the bulky parts. Dependency folders are skipped either way.
- A per-folder ignore file (default `.bushelignore`, gitignore syntax) works in **any** backed-up folder.
- `.env` files and other names in `secrets.file_patterns` are routed into the encrypted secrets bundle, never copied in plain text, even when git ignores them or their folder. This needs the `secrets` category on and a passphrase set; otherwise they aren't backed up at all. Folders skipped by `backup-excludes` or `.bushelignore` are not searched.

**Destinations:** use as many as you like. Each one has a profile: `full`, or `essentials` (configs, secrets and inventory only).
```bash
bushel backup dest add nas    --type smb      --url smb://<host>/<share>/Bushel   # Keychain credentials are used to mount
bushel backup dest add usb    --type folder   --path /Volumes/<Drive>/Bushel
bushel backup dest add cloud  --type icloud                                       # essentials by default (small quota)
bushel backup dest add work   --type onedrive
bushel backup dest test nas
```
Each destination holds `<machine>/current/` (a mirror), `<machine>/changed/<date>/` (replaced or deleted files, kept for `keep_changed_days`), `<machine>/secrets/` (encrypted bundles) and `manifest.json`.

**Schedule:** `bushel backup schedule set --frequency daily|weekly|hourly --time 02:00 [--weekday sun] [--catch-up on|off] [--ac-power on|off] [--priority auto|normal|low]`, then `bushel backup schedule install`.
- The LaunchAgent `io.bushel.backup` fires at the scheduled time, at login, and hourly.
- A backup only runs when one is actually due.
- With **catch-up** (on by default), a run missed because the Mac was off or asleep, or the NAS was unreachable, happens as soon as possible afterwards.
- **Priority** applies to scheduled runs only. `auto` (default) runs at normal speed for a first or large backup and lets macOS throttle small routine ones. Manual runs are always normal.

**Incomplete backups:** a folder macOS won't let Bushel read is listed, the run is marked `partial`, `verify` fails, and earlier copies at the destination are kept (never treated as deleted). Scheduled runs use the LaunchAgent's Python, which can have fewer privacy permissions than your Terminal. Either grant that Python access (Full Disk Access applies to every script it runs), or exclude the folder in `paths.exclude`. 

**Photos library:** `bushel backup photos include|skip` (also in the setup wizard, GUI and TUI **[H]**). Bushel never skips it on its own.
- `include` (default) backs up what is on this Mac. With iCloud Photos' *Optimize Mac Storage*, many originals are only in iCloud, so they are not in this backup. To include them, choose *Download Originals to this Mac* in Photos first (needs the disk space). Quit Photos while backing up.
- `skip` leaves it out, and copies already at the destination are kept. Choose it only if everything is in iCloud Photos or copied elsewhere. iCloud is sync, not a backup: deleting a photo deletes it on every device.
- Restore puts a library beside any existing one, as `<name> (Bushel restore).photoslibrary`, and never merges the two.

The same features are in the GUI (**💾 Backup & Restore** tab, plus an Overview card) and the TUI (screen **[7]**). The GUI tab has five parts: Status (readiness and coverage), Restore (with a file browser), What's backed up, Destinations and Schedule. Changed settings are saved together from the bar at the bottom. In the TUI, **[?]** lists every key of a screen.

### 🔁 Migrating to a New Mac
The full guide, including options, single files, older versions and interrupted restores, is in **[docs/RESTORE.md](docs/RESTORE.md)**.

On the **old** Mac:
1. `bushel backup audit`: commit and push dirty/unpushed repos (or accept them), and note the manual apps.
2. Make sure you have the secrets passphrase in your password manager.
3. `bushel backup run`, then `bushel backup verify`. Both must report OK / in sync.
4. Sign out of iCloud (this also turns off Find My), the App Store and licensed apps.
5. **System Settings → General → Transfer or Reset → Erase All Content and Settings.**

On the **new** Mac:
1. Run the one-line bootstrap (above), then `bushel setup`.
2. `bushel backup dest add nas --type smb --url smb://<host>/<share>/Bushel` (or point `--from` at any folder). The setup wizard does the same and tells you when it finds existing backups there.
3. `bushel restore --from nas --dry-run` to review the plan, then `bushel restore --from nas`.
   - Software is reinstalled from the inventory.
   - Existing files that differ are kept as `*.bushel-pre-restore*`.
   - Secrets are unlocked with your passphrase.
4. Work through the printed post-restore checklist: a script that installs the manually installed apps Homebrew has, one for screen timeouts and default apps, one for LaunchAgents and the crontab, the apps left to reinstall by hand, sign-ins and `ssh-add`. Then run `bushel backup setup` (or TUI [7] → [U], or the GUI wizard) to start backing up the new Mac.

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
| **🐳 Podman / Docker** | `podman system prune -a -f`, container cache dirs, `docker system prune -a -f` | Reclaims unused images and stopped containers. Volumes are kept |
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
