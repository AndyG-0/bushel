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
        ansible-playbook playbooks/cleanup.yml
        ;;
    --dry-run|--preview)
        ansible-playbook playbooks/cleanup.yml -e "dry_run=true"
        ;;
    --update)
        ansible-playbook playbooks/update.yml
        ;;
    --report)
        python3 scripts/generate_html_report.py
        open ~/.mac-os-setup/reports/latest.html
        ;;
    --schedule)
        ansible-playbook playbooks/schedule.yml
        ;;
    --help|-h)
        echo "macOS Ansible Management Suite"
        echo "Usage:"
        echo "  ./run.sh             Launch interactive Terminal User Interface (TUI)"
        echo "  ./run.sh --cleanup   Execute disk cleanup immediately"
        echo "  ./run.sh --dry-run   Preview disk cleanup without deleting"
        echo "  ./run.sh --update    Run software updates (Brew + pipx)"
        echo "  ./run.sh --report    Generate and open HTML disk report"
        echo "  ./run.sh --schedule  Configure daily LaunchAgent schedule"
        ;;
    *)
        # Default to interactive TUI
        python3 cli/tui.py
        ;;
esac
