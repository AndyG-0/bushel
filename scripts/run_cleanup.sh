#!/usr/bin/env bash
# Wrapper script used by CLI, Makefile, and LaunchAgent daily automation
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$WORKSPACE_DIR" || exit 1

echo "=================================================================="
echo "🍎 [$(date '+%Y-%m-%d %H:%M:%S')] Starting Automated macOS Maintenance"
echo "=================================================================="

if ! command -v ansible-playbook &>/dev/null; then
    echo "❌ ansible-playbook not found in PATH."
    exit 1
fi

MODE="${1:-default}"

# Read schedule & channel flags from group_vars/all.yml
RUN_AUTO_PULL=true
RUN_RERUN_SETUP=true
RUN_CLEANUP=true
RUN_UPDATE=true

if [ -f "group_vars/all.yml" ]; then
    PULL_FLAG=$(grep -E "^schedule_auto_pull:" group_vars/all.yml | awk '{print $2}')
    RERUN_FLAG=$(grep -E "^schedule_rerun_playbook:" group_vars/all.yml | awk '{print $2}')
    CLEANUP_FLAG=$(grep -E "^schedule_include_cleanup:" group_vars/all.yml | awk '{print $2}')
    UPDATE_FLAG=$(grep -E "^schedule_include_updates:" group_vars/all.yml | awk '{print $2}')
    if [ "$PULL_FLAG" = "false" ]; then RUN_AUTO_PULL=false; fi
    if [ "$RERUN_FLAG" = "false" ]; then RUN_RERUN_SETUP=false; fi
    if [ "$CLEANUP_FLAG" = "false" ]; then RUN_CLEANUP=false; fi
    if [ "$UPDATE_FLAG" = "false" ]; then RUN_UPDATE=false; fi
fi

if [ "$MODE" = "--only-cleanup" ]; then
    echo "🧹 Mode: Disk Cleanup Only"
    python3 -m cli.main cleanup "${@:2}"
elif [ "$MODE" = "--only-update" ]; then
    echo "🔄 Mode: Software Updates Only"
    python3 -m cli.main update "${@:2}"
elif [ "$MODE" = "--all" ]; then
    echo "🚀 Mode: Full Maintenance (Cleanup & Updates)"
    python3 -m cli.main cleanup "${@:2}"
    python3 -m cli.main update "${@:2}"
elif [[ "$1" == -* ]]; then
    # Passed custom ansible flags (e.g. -e "dry_run=true")
    echo "🧹 Mode: Custom Cleanup"
    if [[ "$*" == *"dry_run=true"* ]]; then
        python3 -m cli.main cleanup --dry-run
    else
        ansible-playbook playbooks/cleanup.yml "$@"
    fi
else
    # Default scheduled daemon execution
    if [ "$RUN_AUTO_PULL" = true ]; then
        echo "📡 [1/3] Syncing Release Channel from GitHub Pages..."
        if [ "$RUN_RERUN_SETUP" = true ]; then
            python3 -m cli.main channel sync --rerun
        else
            python3 -m cli.main channel sync
        fi
    else
        echo "⏭️ [1/3] Skipping GitHub Auto-Pull (disabled in schedule settings)."
    fi

    if [ "$RUN_CLEANUP" = true ]; then
        echo "🧹 [2/3] Executing Scheduled Disk Cleanup..."
        python3 -m cli.main cleanup
    else
        echo "⏭️ [2/3] Skipping Disk Cleanup (disabled in schedule settings)."
    fi

    if [ "$RUN_UPDATE" = true ]; then
        echo "🔄 [3/3] Executing Scheduled Software & Brew Updates..."
        python3 -m cli.main update all
    else
        echo "⏭️ [3/3] Skipping Software Updates (disabled in schedule settings)."
    fi
fi

echo "=================================================================="
echo "✅ [$(date '+%Y-%m-%d %H:%M:%S')] macOS Maintenance Tasks Completed"
echo "=================================================================="
