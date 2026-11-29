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

# The user's settings win over the release defaults in group_vars/all.yml
if [ -z "${BUSHEL_SETTINGS_FILE:-}" ]; then
    case "${BUSHEL_ENV:-$WORKSPACE_DIR}" in
        global|"$HOME/.local/share/bushel/channels"/*)
            BUSHEL_SETTINGS_FILE="${BUSHEL_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/bushel}/settings.yml" ;;
        *)
            BUSHEL_SETTINGS_FILE="$WORKSPACE_DIR/.bushel/settings.yml" ;;
    esac
fi
export BUSHEL_SETTINGS_FILE

setting() {
    local file value
    for file in "$BUSHEL_SETTINGS_FILE" group_vars/all.yml; do
        [ -f "$file" ] || continue
        value="$(grep -E "^$1:" "$file" | tail -n 1 | awk '{print $2}')"
        if [ -n "$value" ]; then
            echo "$value"
            return
        fi
    done
}

RUN_AUTO_PULL=true
RUN_RERUN_SETUP=true
RUN_CLEANUP=true
RUN_UPDATE=true
FAILED=0
if [ "$(setting schedule_auto_pull)" = "false" ]; then RUN_AUTO_PULL=false; fi
if [ "$(setting schedule_rerun_playbook)" = "false" ]; then RUN_RERUN_SETUP=false; fi
if [ "$(setting schedule_include_cleanup)" = "false" ]; then RUN_CLEANUP=false; fi
if [ "$(setting schedule_include_updates)" = "false" ]; then RUN_UPDATE=false; fi

if [ "$MODE" = "--only-cleanup" ]; then
    echo "🧹 Mode: Disk Cleanup Only"
    python3 -m cli.main cleanup "${@:2}" || FAILED=1
elif [ "$MODE" = "--only-update" ]; then
    echo "🔄 Mode: Software Updates Only"
    python3 -m cli.main update "${@:2}" || FAILED=1
elif [ "$MODE" = "--all" ]; then
    echo "🚀 Mode: Full Maintenance (Cleanup & Updates)"
    python3 -m cli.main cleanup "${@:2}" || FAILED=1
    python3 -m cli.main update "${@:2}" || FAILED=1
elif [[ "$1" == -* ]]; then
    # Passed custom ansible flags (e.g. -e "dry_run=true")
    echo "🧹 Mode: Custom Cleanup"
    if [[ "$*" == *"dry_run=true"* ]]; then
        python3 -m cli.main cleanup --dry-run || FAILED=1
    else
        ansible-playbook playbooks/cleanup.yml "$@" || FAILED=1
    fi
else
    # Default scheduled daemon execution
    if [ "$RUN_AUTO_PULL" = true ]; then
        echo "📡 [1/3] Syncing Release Channel from GitHub Pages..."
        if [ "$RUN_RERUN_SETUP" = true ]; then
            python3 -m cli.main channel sync --rerun || FAILED=1
        else
            python3 -m cli.main channel sync || FAILED=1
        fi
    else
        echo "⏭️ [1/3] Skipping GitHub Auto-Pull (disabled in schedule settings)."
    fi

    if [ "$RUN_CLEANUP" = true ]; then
        echo "🧹 [2/3] Executing Scheduled Disk Cleanup..."
        python3 -m cli.main cleanup || FAILED=1
    else
        echo "⏭️ [2/3] Skipping Disk Cleanup (disabled in schedule settings)."
    fi

    if [ "$RUN_UPDATE" = true ]; then
        echo "🔄 [3/3] Executing Scheduled Software & Brew Updates..."
        python3 -m cli.main update all || FAILED=1
    else
        echo "⏭️ [3/3] Skipping Software Updates (disabled in schedule settings)."
    fi
fi

echo "=================================================================="
if [ "$FAILED" -eq 0 ]; then
    echo "✅ [$(date '+%Y-%m-%d %H:%M:%S')] macOS Maintenance Tasks Completed"
else
    echo "⚠️  [$(date '+%Y-%m-%d %H:%M:%S')] macOS Maintenance finished with problems; see above"
fi
echo "=================================================================="
exit "$FAILED"
