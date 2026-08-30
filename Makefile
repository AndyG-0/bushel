.PHONY: help bootstrap tui cleanup cleanup-dry update schedule report check-disk all

help:
	@echo "🍎 macOS Ansible Setup, Maintenance & Disk Cleanup Suite"
	@echo ""
	@echo "Interactive:"
	@echo "  make tui          - Launch interactive Terminal User Interface (default)"
	@echo ""
	@echo "Cleanup & Maintenance:"
	@echo "  make cleanup      - Run all safe disk cleanup tasks & generate report"
	@echo "  make cleanup-dry  - Preview cleanup in dry-run mode"
	@echo "  make update       - Upgrade Homebrew packages and pipx tools"
	@echo "  make schedule     - Install & activate daily LaunchAgent (09:00 AM)"
	@echo "  make report       - Generate and open HTML disk & large file report"
	@echo "  make check-disk   - Quick terminal disk & category summary"
	@echo "  make all          - Run cleanup and updates"
	@echo ""
	@echo "Setup:"
	@echo "  make bootstrap    - Install Ansible & Galaxy collection requirements"

default: tui

bootstrap:
	@./scripts/bootstrap.sh

tui:
	@./run.sh

cleanup:
	@./scripts/run_cleanup.sh

cleanup-dry:
	@./scripts/run_cleanup.sh -e "dry_run=true"

update:
	@ansible-playbook playbooks/update.yml

schedule:
	@ansible-playbook playbooks/schedule.yml

report:
	@python3 scripts/generate_html_report.py
	@open ~/.mac-os-setup/reports/latest.html

check-disk:
	@python3 cli/disk_scanner.py

all: cleanup update
