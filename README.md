# 🍎 macOS Ansible Setup, Maintenance & Disk Cleanup Suite

A modular, production-grade **Ansible automation framework & interactive Terminal User Interface (TUI)** designed for managing personal MacBooks on macOS (Apple Silicon).

Tailored for maximizing free storage on 512GB SSDs through safe, automated disk reclamation, software upgrades, and interactive reporting.

---

## 🚀 Quick Start

### 1. Interactive Terminal User Interface (TUI)
Simply run:
```bash
./run.sh
# or
make tui
```
Use `[↑/↓]` to navigate, `[Space]` to toggle categories, and press `[C]` to clean, `[D]` for dry-run preview, `[R]` for the HTML report, or `[U]` for software updates.

### 2. One-Liner CLI Commands
```bash
# Preview cleanup without deleting anything (Dry Run)
make cleanup-dry

# Execute safe disk cleanup and generate HTML report
make cleanup

# Update Homebrew packages and pipx tools
make update

# Generate and view the HTML disk & large file report in your browser
make report

# Schedule daily automated cleanup & report rotation (09:00 AM)
make schedule

# Quick terminal disk & category summary
make check-disk
```

---

## 🧹 What Gets Cleaned (Safe-Only by Default)

| Category | Reclaimed Targets | Safe Guardrails |
| :--- | :--- | :--- |
| **🗑️ Lume Residuals** | `~/.lume` (including 34GB VM disk image), `~/Library/Caches/lume`, `~/Library/HTTPStorages/lume` | Complete purge of leftover uninstalled Lume data |
| **🐳 Podman / Docker** | `podman system prune -a --volumes -f`, container cache dirs, `docker system prune` | Reclaims unused images, stopped containers, and dangling volumes |
| **🛠️ Xcode & Developer** | `~/Library/Developer/Xcode/DerivedData`, `CoreSimulator/Caches`, `xcrun simctl delete unavailable` | Recreates empty DerivedData; removes broken/unavailable simulator runtimes |
| **📦 Package Managers** | `uv`, `pip`, `npm`, `pnpm`, `yarn`, `gradle`, `cargo`, `go`, `pre-commit`, `ms-playwright` | Cleans downloaded tarballs, package caches, and old build artifacts |
| **🧹 Temporary Files** | `$TMPDIR` test artifacts (`pytest-*`, `tilora-e2e-*`, `*.xcresult`, `node-compile-cache`), user `~/tmp` > 3 days | Ignores Unix domain sockets and active system locks |
| **🌐 App & Browser Caches**| `*-updater` caches, browser disk caches (Chrome, Edge, Chromium), Claude desktop web caches | Preserves user profiles, logins, cookies, and bookmarks |
| **📜 System Logs & Trash**| `~/.Trash`, `~/Library/Logs` & crash reports older than 7 days | Preserves recent diagnostic logs |

---

## 📊 Interactive HTML Report & 5-Day Retention

After each cleanup (or via `make report`), a standalone HTML report is generated at:
`~/.mac-os-setup/reports/latest.html`

**Features:**
- Real-time SSD capacity meter and breakdown.
- Prominent directory size summary cards.
- Interactive, searchable table of all files exceeding **100 MB** with categorized badges (Virtual Machines, Archives, Videos, AI Models, Build Artifacts, Caches).
- **5-Day Retention Policy:** Automatically purges reports older than 5 days to ensure the reports directory stays lightweight.

---

## ⏰ Daily Automation via macOS LaunchAgent

Automate daily cleanup and reporting at **09:00 AM**:
```bash
make schedule
```
- Installs `~/Library/LaunchAgents/io.bushel.maintenance.plist`.
- Logs stdout and stderr to `~/Library/Logs/mac-os-setup/daily-cleanup.log`.
- To unload or disable:
  ```bash
  launchctl unload ~/Library/LaunchAgents/io.bushel.maintenance.plist
  ```

---

## 🏷️ Ansible Tags Reference

Run specific roles independently:
```bash
# Run only Podman cleanup
ansible-playbook playbooks/cleanup.yml --tags podman

# Run only Xcode DerivedData & Simulators
ansible-playbook playbooks/cleanup.yml --tags xcode

# Run only dev package caches
ansible-playbook playbooks/cleanup.yml --tags dev

# Run only temporary directory cleanup
ansible-playbook playbooks/cleanup.yml --tags tmp

# Run only Homebrew upgrades and cleanup
ansible-playbook playbooks/update.yml --tags brew
```

---

## ⚙️ Configuration (`group_vars/all.yml`)

Adjust thresholds, toggles, retention days, and schedules directly in `group_vars/all.yml`:
```yaml
# master toggles
cleanup_lume_enabled: true
cleanup_containers_enabled: true
cleanup_xcode_enabled: true
cleanup_dev_caches_enabled: true
cleanup_tmp_enabled: true
cleanup_app_caches_enabled: true
cleanup_system_enabled: true

# thresholds and retention
large_file_threshold_mb: 100
report_retention_days: 5
tmp_retention_days: 3
log_retention_days: 7
schedule_daily_hour: 9
schedule_daily_minute: 0
```
