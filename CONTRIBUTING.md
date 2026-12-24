# Contributing Guide (For Developers)

Thank you for contributing to the **macOS Blueprint Setup, Maintenance & Disk Suite**! This document covers the repository architecture, how to add new provisioning roles or catalog packages, how to maintain CLI & GUI feature parity, how release channels (`edge`, `test`, `stable`) work, and how to run quality checks locally.

---

## 🏗️ Architecture Overview

```
bushel/
├── ansible.cfg                 # Ansible configuration
├── group_vars/
│   └── all.yml                 # Single source of truth for toggles, blueprint lists, schedule & channel settings
├── inventory/
│   └── hosts.ini               # Localhost macbook inventory
├── playbooks/
│   ├── setup.yml               # Brand-new MacBook blueprint provisioning playbook
│   ├── cleanup.yml             # Safe disk space reclamation & HTML report generation
│   ├── update.yml              # Software upgrades (Brew, MAS, Microsoft MAU, DevTools, macOS)
│   ├── schedule.yml            # Daily LaunchAgent daemon installation & reload
│   └── site.yml                # Master playbook importing setup, cleanup, and update
├── roles/
│   ├── setup_homebrew/         # Homebrew & core CLI formulas (state: present only)
│   ├── setup_shell/            # Oh My Zsh, Powerlevel10k/11k, plugins, ~/.zshrc.d & Nerd Fonts
│   ├── setup_languages/        # Python, Node/NVM, Rust, Go, Java/SDKMAN, .NET, Ruby, Swift, C/C++, Lua
│   ├── setup_podman/           # Podman container engine, VM init & docker=podman alias
│   ├── setup_vscode/           # Visual Studio Code app, CLI link & blueprint extensions
│   ├── setup_optional/         # Optional catalog casks enabled via CLI/GUI
│   ├── cleanup_*/              # Modular safe disk cleanup roles (lume, containers, xcode, dev, tmp, apps, system)
│   ├── update_*/               # Modular software update roles (brew, mas, software, system)
│   ├── report_generator/       # Standalone interactive HTML storage report role
│   └── schedule_daemon/        # LaunchAgent plist rendering & launchctl management
├── bushel                      # Unified CLI/TUI/GUI executable (runs isolated locally as ./bushel or globally via ~/.local/bin/bushel)
├── cli/
│   ├── main.py                 # Unified CLI entrypoint (`python3 -m cli.main` / `bushel <cmd>`)
│   ├── tui.py                  # Interactive Curses Terminal User Interface (TUI)
│   ├── catalog.py              # Core Blueprint & Optional Catalog definitions + live install detection
│   ├── channel_manager.py      # Release channels (`stable`, `test`, `edge`) & GitHub Pages manifest sync
│   ├── brew_manager.py         # Homebrew auto-update controller
│   ├── state_manager.py        # Playbook execution wrapper, run ledger (`status.json`, `history.json`) & logs
│   ├── disk_scanner.py         # Fast disk usage & category size scanner
│   ├── actions.py              # Shared action layer used by CLI, TUI & GUI (incl. backup_summary())
│   ├── backup_config.py        # ~/.config/bushel/backup.toml + backup-excludes: defaults, validation, shared mutations
│   ├── ignore_rules.py         # gitignore-style matcher (dependency excludes, .gitignore, .bushelignore)
│   ├── backup_manager.py       # Backup engine: selection, mirror + changed/ history, encrypted secrets DMG, audit, verify
│   ├── backup_schedule.py      # io.bushel.backup LaunchAgent + pure is_due() catch-up decision
│   ├── backup_cli.py           # `bushel backup …` / `bushel restore` subcommands & shared human printers
│   ├── backup_setup.py         # Setup wizard shared by CLI/TUI/GUI: checklist, atomic apply_setup, prompt flow
│   ├── restore_manager.py      # Restore: reinstall inventory, place files (*.bushel-pre-restore), unlock secrets
│   ├── git_signing.py          # Is git set up to sign with the GPG key, and does GitHub have it (restore checklist, doctor)
│   └── restore_scripts.py      # Finds manual apps in Homebrew; writes the software and background-jobs scripts
├── gui/
│   ├── server.py               # Zero-dependency ThreadingHTTPServer REST API + static asset server
│   ├── backup_api.py           # /api/backup* & /api/restore endpoints + background job runner
│   └── static/                 # Single-Page Application (`index.html`, `styles.css`, `app.js`)
├── channels/
│   ├── bootstrap.sh            # GitHub Pages non-destructive curl bootstrap installer
│   ├── channels.json           # GitHub Pages release channel manifest mapping stable/test/edge -> Git tags
│   └── index.html              # GitHub Pages human-readable channel viewer & install guide
├── scripts/
│   ├── bootstrap.sh            # Zero-to-hero bootstrap (installs into ~/.local/share/bushel/channels/<channel>)
│   ├── run_cleanup.sh          # Scheduled LaunchAgent execution wrapper (Auto-Pull -> Rerun -> Clean -> Update)
│   └── generate_html_report.py # Standalone HTML disk report generator
└── tests/                      # Unit & integration test suite (`unittest`)
```

---

## 🧭 Core Design Principles

1. **Homebrew Owns Package Versions (`state: present` Only)**:
   - Ansible roles (`setup_homebrew`, `setup_languages`, `setup_optional`, etc.) must **only** install Homebrew formulas and casks with `state: present`.
   - Never hardcode package versions or use Ansible to force downgrades/upgrades during `setup.yml`. Ongoing upgrades are handled by Homebrew and controlled via `cli/brew_manager.py` (`bushel brew-autoupdate` or the GUI).
2. **100% CLI and GUI Feature Parity**:
   - Every capability added to `cli/main.py` **must** also be exposed via `gui/server.py` REST endpoints and wired into `gui/static/` (`index.html` / `app.js`), and vice versa.
   - All playbook executions triggered from the CLI, GUI, TUI, or LaunchAgent must go through [`execute_playbook()`](cli/state_manager.py) so `~/.local/state/mac-os-setup/status.json`, `history.json`, and `~/.local/state/mac-os-setup/logs/` stay accurate.
3. **Zero External Python Dependencies for CLI & GUI**:
   - Keep `cli/` and `gui/` built on the Python 3 standard library (`http.server`, `urllib`, `json`, `argparse`, `curses`, `subprocess`, `unittest`) so they work immediately on a brand-new MacBook before any third-party pip packages exist.
4. **Idempotency & Dry-Run Support**:
   - Every Ansible role must respect `dry_run: true` (`when: not (dry_run | default(false))`) and be safe to re-run repeatedly without overwriting user customizations in `~/.zshrc` or `~/.zshrc.d/`.

---

## 🛠️ Common Developer Workflows

### 1. Adding a New Optional Application
1. Add the package metadata to `OPTIONAL_CATALOG_ITEMS` in [`cli/catalog.py`](cli/catalog.py):
   ```python
   {
       "id": "my-app",
       "category": "Developer GUI Tools",
       "name": "My App",
       "description": "Short description of what My App does",
       "cask": "my-app",
       "app_path": "/Applications/My App.app",
   }
   ```
2. Both the CLI (`bushel optional list`, `bushel optional enable my-app`) and the GUI (**Optional Installs** tab) will automatically discover, detect, and manage the new item.
3. Add or update unit test assertions in [`tests/test_catalog_and_brew.py`](tests/test_catalog_and_brew.py).

### 2. Adding a New Core Blueprint Component or Role
1. Add any new Homebrew formulas or defaults to [`group_vars/all.yml`](group_vars/all.yml).
2. Create or update the role under `roles/<role_name>/tasks/main.yml` and wire it into [`playbooks/setup.yml`](playbooks/setup.yml) with appropriate Ansible tags.
3. Register the component in `CORE_BLUEPRINT_ITEMS` in [`cli/catalog.py`](cli/catalog.py) so CLI `status` and the GUI **Core Blueprint** tab display live installation detection.
4. Add the role name to `expected_roles` in [`tests/test_ansible_playbooks.py`](tests/test_ansible_playbooks.py).

### 3. Managing Release Channels (`stable`, `test`, `edge`)
Release channels are controlled by [`channels/channels.json`](channels/channels.json), which is deployed to GitHub Pages by [`.github/workflows/pages.yml`](.github/workflows/pages.yml):
1. Create and push a Git tag for the release:
   ```bash
   git tag -a v1.2.0-rc.1 -m "Release candidate v1.2.0-rc.1"
   git push origin v1.2.0-rc.1
   ```
2. Update the target channel (`edge`, `test`, or `stable`) in [`channels/channels.json`](channels/channels.json) to point to the new tag and push to `main`.
3. GitHub Actions validates the JSON schema and publishes the updated `channels.json` to GitHub Pages. Clients on that channel will automatically pull and checkout the tag on their next scheduled sync or when running `bushel channel sync --rerun`.

---

### 4. Working on Backup & Restore
- All three front ends (CLI `backup_cli.py`, TUI screen `[7]`, GUI `backup_api.py`) mutate config **only** through the helpers in `backup_config.py` (`apply_schedule`, `apply_workspaces`, `set_categories`, `update_destination`, …), so validation is identical everywhere.
- First-time setup lives in `backup_setup.py`: `run_interactive(io)` drives both the CLI and TUI prompts, and `apply_setup(plan)` (also used by `POST /api/backup/setup`) validates the whole plan before saving anything. Destination tests and audits go through `backup_setup.test_destination` / `run_audit` so the setup checklist stays accurate. `apply_setup` never installs the LaunchAgent when `HOME` is sandboxed.
- Never test against your real home. Set `HOME`, `BUSHEL_CONFIG_DIR` and `BUSHEL_STATE_DIR` to temp dirs, as `tests/test_backup.py` does. `defaults import` and Keychain writes are skipped automatically when `HOME` is not your real home.
- Personal values (NAS host, share names) belong only in `~/.config/bushel/`. Use placeholders like `smb://<host>/<share>` in code, docs and tests.

## 🧪 How to Test Locally (Automated & Interactive)

### 1. Automated Unit, Integration & CI Suite
Run the full local CI pipeline (71 unit & integration tests + Python, Bash, JSON, and Ansible syntax validation):

```bash
# Run the complete CI pipeline (lint + all unit/integration tests)
make ci

# Or run lint and test steps individually:
make lint
make test
```

You can also run individual test suites directly when working on a specific subsystem:
```bash
python3 tests/test_cli_main.py           # CLI subcommands & JSON output parity
python3 tests/test_gui_server.py         # GUI HTTP server & REST API endpoints
python3 tests/test_channel_manager.py    # Release channels (stable, test, edge) & GitHub sync
python3 tests/test_catalog_and_brew.py   # Blueprint/Optional catalog & Brew auto-update
python3 tests/test_state_and_logs.py     # Playbook run state ledger & log capture
python3 tests/test_ansible_playbooks.py  # Ansible playbook syntax, roles & plist templates
python3 tests/test_shell_scripts.py      # Bash syntax & executable permissions
python3 tests/test_tui.py                # Curses TUI helpers & key routing
python3 tests/test_disk_scanner.py       # Storage category scanner
python3 tests/test_generate_html_report.py # HTML storage report generator
```

### 2. Static Analysis & Linters Used in GitHub Actions CI
All linters used in CI are installed as part of the Core Blueprint and can be run locally:
```bash
# Lint Bash scripts
shellcheck bushel scripts/bootstrap.sh scripts/run_cleanup.sh

# Lint GitHub Actions workflows (.github/workflows/ci.yml & pages.yml)
actionlint

# Lint Python code
flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics --exclude=.git,__pycache__,build,dist

# Lint YAML playbooks, roles, and group_vars
yamllint -d "{extends: default, rules: {line-length: {max: 200}, truthy: disable, comments: disable, indentation: {spaces: 2, indent-sequences: whatever}}}" playbooks/ roles/ group_vars/ requirements.yml .github/workflows/
```

---

### 3. Safe Local End-to-End CLI Testing (Dry-Run Mode)
Every modifying command in `bushel` supports `--dry-run` so you can verify playbook execution, state recording, and log capture locally without installing packages or deleting files:

```bash
# 1. Verify `bushel` is linked in ~/.local/bin and check overall status
which bushel
bushel status

# 2. Dry-run the full master playbook (site.yml) and verify state/log tracking
bushel run --dry-run
bushel logs --history
bushel logs --last --tail 40

# 3. Dry-run initial MacBook blueprint setup (all or specific tags)
bushel setup --dry-run
bushel setup --core --shell --vscode --dry-run

# 4. Dry-run safe disk cleanup
bushel cleanup --dry-run

# 5. Test release channel inspection and dry-run GitHub tag sync
bushel channel status
bushel channel sync --dry-run

# 6. Test catalog inspection and Homebrew auto-update status
bushel optional list
bushel brew-autoupdate status
```

---

### 4. Testing the GUI & TUI Locally

#### Local Web / Desktop GUI (`gui/server.py`)
```bash
# Launch the GUI server and automatically open the desktop window / browser at http://127.0.0.1:8765
bushel gui

# Launch with HTTP request debug logging enabled in the terminal:
MAC_SETUP_GUI_DEBUG=1 bushel gui --port 8765

# Launch the backend server headless (without opening a browser window) to test REST endpoints via curl:
bushel gui --no-browser --port 8765
curl -s http://127.0.0.1:8765/api/status | python3 -m json.tool
```

**What to verify in the GUI:**
1. **Overview & Status Tab**: Confirm the *Last Playbook Run* card matches `bushel status`, SSD usage bar renders, and clicking `🔍 Dry-Run Cleanup` streams a new run into the history ledger.
2. **Core Blueprint Tab**: Confirm installed badges (`✓ Installed`) match your Mac's installed languages, shell tools, Podman, and VS Code extensions.
3. **Optional Installs Tab**: Toggle an optional app on/off and verify `bushel optional list` reflects the same change in `group_vars/all.yml`.
4. **Channels & Automation Tab**: Switch between `stable`, `test`, and `edge`, toggle Homebrew Auto-Update or Scheduled GitHub Auto-Pull, and verify `bushel status` reflects the updated settings.
5. **Backup & Restore Tab**: Add a `folder` destination pointing at a temp dir, run `🔍 Dry-Run` and `💾 Back Up Now` (output streams into the run drawer), then `🧪 Verify`, and confirm `bushel backup` shows the same status.
6. **Logs & Run History Tab**: Click `View Log` on any run in the table to inspect the captured Ansible output from `~/.local/state/mac-os-setup/logs/`.

#### Interactive Terminal UI (`cli/tui.py`)
```bash
# Launch the Curses TUI
bushel tui
# (or simply run `bushel` with no arguments)
```
**What to verify in the TUI:**
- Main menu displays live status parity (`Mode`, `Channel`, `Last Run`, `Disk`, `Daily Automation`, `Brew Auto-Update`) and shortcuts `[1-7]`, `[M]` (Manual Playbook Run), `[S]` (Scheduler), `[R]` (HTML Report), `[G]` (Launch GUI).
- All 7 modules (`[1]` Upgrades, `[2]` Storage, `[3]` Core Blueprint, `[4]` Optional Catalog, `[5]` Channels/Brew/Schedule, `[6]` Logs & Manual Run, `[7]` Backup & Restore) stay synchronized with CLI and GUI state; playbook runs go through `execute_playbook()`.

---

## 📄 License
Contributions are released under the [MIT License](LICENSE). Please follow the [Code of Conduct](CODE_OF_CONDUCT.md), and report vulnerabilities as described in [SECURITY.md](SECURITY.md).
