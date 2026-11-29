.PHONY: help doctor bootstrap install-global run setup tui gui status optional channel brew-autoupdate logs cleanup cleanup-dry update update-brew update-mas update-apps update-devtools check-outdated outdated storage blueprint schedule report check-disk all test lint ci

help:
	@echo "🍎 Bushel — macOS Blueprint Setup, Maintenance & Disk Cleanup Suite"
	@echo ""
	@echo "Interfaces (Feature Parity):"
	@echo "  make run              - Manually run the full playbook (site.yml)"
	@echo "  make gui              - Launch Local Web / Desktop GUI Dashboard"
	@echo "  make tui              - Launch interactive Terminal User Interface (default)"
	@echo "  make status           - Show CLI status (last run, channel, brew auto-update, disk)"
	@echo "  make doctor           - Test whether this Mac could be restored from its backups"
	@echo ""
	@echo "Provisioning & Channels:"
	@echo "  make bootstrap        - Zero-to-hero bootstrap (Xcode CLT, Brew, Python, Ansible & global install)"
	@echo "  make install-global   - Sync repo to isolated global channel dir (~/.local/share/bushel/channels/<ch>)"
	@echo "  make setup            - Run initial brand-new MacBook blueprint setup playbook"
	@echo "  make optional         - List core blueprint and optional software catalog"
	@echo "  make channel          - Show release channel (stable, test, edge) & GitHub tag status"
	@echo "  make brew-autoupdate  - Show Homebrew auto-update status"
	@echo "  make logs             - Show playbook run history and execution logs"
	@echo ""
	@echo "Cleanup & Maintenance:"
	@echo "  make cleanup          - Run all safe disk cleanup tasks & generate report"
	@echo "  make cleanup-dry      - Preview cleanup in dry-run mode"
	@echo "  make update           - Upgrade all software (Brew, Casks, App Store, Apps & Dev Tools)"
	@echo "  make update-brew      - Upgrade Homebrew formulas and casks (--greedy)"
	@echo "  make update-mas       - Upgrade Mac App Store applications"
	@echo "  make update-apps      - Upgrade standalone applications (Microsoft AutoUpdate)"
	@echo "  make update-devtools  - Upgrade developer CLI tools (pipx, uv, npm, pnpm, gh)"
	@echo "  make check-outdated   - Scan and check for outdated software across all managers"
	@echo "  make outdated         - Same as check-outdated (bushel outdated)"
	@echo "  make storage          - List cleanup categories with sizes (bushel storage)"
	@echo "  make blueprint        - List core blueprint items & VS Code extensions (bushel blueprint)"
	@echo "  make schedule         - Install & activate daily LaunchAgent"
	@echo "  make report           - Generate and open HTML disk & large file report"
	@echo "  make check-disk       - Quick terminal disk & category summary"
	@echo "  make all              - Run cleanup and all updates"
	@echo ""
	@echo "Testing & Quality:"
	@echo "  make test             - Run Python unit tests and Ansible syntax checks"
	@echo "  make lint             - Run syntax verification on Python, Bash, JSON & YAML"
	@echo "  make ci               - Run full lint and test suite locally"

default: tui

bootstrap:
	@./scripts/bootstrap.sh

install-global:
	@./scripts/bootstrap.sh --skip-deps

run:
	@python3 -m cli.main run

setup:
	@python3 -m cli.main setup

gui:
	@python3 -m cli.main gui

tui:
	@./bushel

status:
	@python3 -m cli.main status

doctor:
	@./bushel doctor

optional:
	@python3 -m cli.main optional list

channel:
	@python3 -m cli.main channel status

brew-autoupdate:
	@python3 -m cli.main brew-autoupdate status

logs:
	@python3 -m cli.main logs --history

cleanup:
	@./scripts/run_cleanup.sh --only-cleanup

cleanup-dry:
	@./scripts/run_cleanup.sh -e "dry_run=true"

update:
	@python3 -m cli.main update all

update-brew:
	@python3 -m cli.main update brew

update-mas:
	@python3 -m cli.main update mas

update-apps:
	@python3 -m cli.main update apps

update-devtools:
	@python3 -m cli.main update devtools

check-outdated:
	@python3 -m cli.main outdated

outdated: check-outdated

storage:
	@python3 -m cli.main storage

blueprint:
	@python3 -m cli.main blueprint

schedule:
	@python3 -m cli.main schedule --reload

report:
	@python3 -m cli.main report --open

check-disk:
	@python3 cli/disk_scanner.py

all:
	@./scripts/run_cleanup.sh --all

test:
	@echo "🧪 Running unit & integration tests..."
	@python3 -m unittest discover -s tests -v

lint:
	@echo "🔍 Linting and syntax verification..."
	@python3 scripts/check_sensitive.py --all
	@python3 -m py_compile cli/*.py gui/*.py scripts/generate_html_report.py scripts/check_sensitive.py tests/*.py
	@python3 -c 'import json; json.load(open("channels/channels.json"))'
	@bash -n bushel scripts/bootstrap.sh channels/bootstrap.sh scripts/run_cleanup.sh scripts/pre-commit.hook
	@ansible-playbook playbooks/cleanup.yml playbooks/update.yml playbooks/schedule.yml playbooks/setup.yml playbooks/site.yml --syntax-check
	@echo "✅ All syntax and lint checks passed!"

ci: lint test
	@echo "🎉 CI pipeline validation successful!"
