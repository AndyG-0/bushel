#!/usr/bin/env bash
# macOS Ansible Suite Unified Entrypoint
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Ensure bootstrap if ansible is missing
if ! command -v ansible-playbook &>/dev/null; then
    echo "⚙️ Ansible not found. Running initial bootstrap..."
    ./scripts/bootstrap.sh
fi

case "$1" in
    --cleanup)
        ansible-playbook playbooks/cleanup.yml "${@:2}"
        ;;
    --dry-run|--preview)
        ansible-playbook playbooks/cleanup.yml -e "dry_run=true" "${@:2}"
        ;;
    --update)
        ansible-playbook playbooks/update.yml "${@:2}"
        ;;
    --report)
        python3 scripts/generate_html_report.py
        open ~/.mac-os-setup/reports/latest.html
        ;;
    --schedule)
        if [ -n "$2" ]; then
            python3 -c "
from cli.tui import parse_time_input, update_schedule_in_vars, format_schedule_time
import sys, subprocess, os
parsed = parse_time_input('$2')
if not parsed:
    print('❌ Invalid time format: $2')
    sys.exit(1)
h, m = parsed
update_schedule_in_vars(h, m)
print(f'⚙️ Setting daily schedule to {format_schedule_time(h, m)}...')
cmd = ['ansible-playbook', 'playbooks/schedule.yml', '-e', f'schedule_daily_hour={h} schedule_daily_minute={m}']
subprocess.run(cmd)
print(f'✅ LaunchAgent scheduled and reloaded for {format_schedule_time(h, m)}!')
"
        else
            ansible-playbook playbooks/schedule.yml
        fi
        ;;
    --help|-h)
        echo "macOS Ansible Management Suite"
        echo "Usage:"
        echo "  ./run.sh                  Launch interactive Terminal User Interface (TUI)"
        echo "  ./run.sh --cleanup        Execute disk cleanup immediately"
        echo "  ./run.sh --dry-run        Preview disk cleanup without deleting"
        echo "  ./run.sh --update         Run software updates (Brew + pipx)"
        echo "  ./run.sh --report         Generate and open HTML disk report"
        echo "  ./run.sh --schedule [TIME] Configure daily LaunchAgent (e.g. ./run.sh --schedule 14:30)"
        ;;
    *)
        # Default to interactive TUI
        python3 cli/tui.py
        ;;
esac
