#!/usr/bin/env bash
# Wrapper script used by both CLI and LaunchAgent daily automation
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$WORKSPACE_DIR"

echo "=================================================================="
echo "🍎 [$(date '+%Y-%m-%d %H:%M:%S')] Starting Automated macOS Cleanup & Maintenance"
echo "=================================================================="

if ! command -v ansible-playbook &>/dev/null; then
    echo "❌ ansible-playbook not found in PATH."
    exit 1
fi

ansible-playbook playbooks/cleanup.yml "$@"

echo "=================================================================="
echo "✅ [$(date '+%Y-%m-%d %H:%M:%S')] Cleanup & HTML Reporting Finished"
echo "=================================================================="
