#!/usr/bin/env bash
# Bushel Zero-to-Hero Non-Destructive Bootstrap Script
# Supports both:
#   1. Remote GitHub Pages install: curl -fsSL https://andyg-0.github.io/bushel/bootstrap.sh | bash
#   2. Local repository install:    ./scripts/bootstrap.sh [--channel stable|test|edge] [--setup]
set -e

BREW_INSTALLER_URL="https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh"

# True when someone can answer a prompt. Under `curl | bash` stdin is the script, but the terminal is still there.
can_prompt() {
    [[ -z "${NONINTERACTIVE:-}" ]] && [[ -z "${CI:-}" ]] && { true < /dev/tty; } 2>/dev/null
}

install_homebrew() {
    local installer
    if ! installer="$(curl -fsSL "$BREW_INSTALLER_URL")" || [[ -z "$installer" ]]; then
        echo "❌ Could not download the Homebrew installer from $BREW_INSTALLER_URL." >&2
        echo "💡 Check the network connection, then run this again." >&2
        exit 1
    fi

    # The installer needs sudo, and only asks for a password when its stdin is a terminal
    local status=0
    if can_prompt; then
        echo "🍺 Homebrew not found. Installing it: enter your Mac login password when asked, then press Return."
        /bin/bash -c "$installer" < /dev/tty || status=$?
    else
        echo "🍺 Homebrew not found. Installing it without prompts (no terminal available)..."
        NONINTERACTIVE=1 /bin/bash -c "$installer" < /dev/null || status=$?
    fi

    if [[ -x "/opt/homebrew/bin/brew" ]]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [[ -x "/usr/local/bin/brew" ]]; then
        eval "$(/usr/local/bin/brew shellenv)"
    fi
    if [[ "$status" -ne 0 ]] || ! command -v brew &>/dev/null; then
        echo "❌ Homebrew was not installed (see above)." >&2
        echo "💡 Run this in Terminal from an administrator account, or install Homebrew from https://brew.sh first, then run this again." >&2
        exit 1
    fi
}

# Make `bushel` and `brew` available in new terminals
add_to_login_path() {
    local profile="$HOME/.zprofile" candidate
    if [[ "$(basename "${SHELL:-zsh}")" == "bash" ]]; then
        # bash reads only the first of these that exists, so a new .bash_profile would hide the others
        profile="$HOME/.bash_profile"
        for candidate in .bash_profile .bash_login .profile; do
            if [[ -f "$HOME/$candidate" ]]; then
                profile="$HOME/$candidate"
                break
            fi
        done
    fi

    # Already set, by an earlier run or by the user
    if grep -qE '^[^#]*\.local/bin' "$profile" 2>/dev/null; then
        return 0
    fi
    if { cat >> "$profile"; } 2>/dev/null << 'EOF'

# >>> bushel PATH >>>
if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv)"
fi
export PATH="$HOME/.local/bin:$PATH"
# <<< bushel PATH <<<
EOF
    then
        echo "🔗 Added ~/.local/bin to PATH in $profile"
    else
        echo "⚠️  Could not write $profile. Add this line to your shell profile: export PATH=\"\$HOME/.local/bin:\$PATH\"" >&2
    fi
}

# Everything runs from main, called on the last line: bash then reads the whole script before running it,
# so a partial download does nothing and commands started here can't swallow the rest of a piped script.
main() {
CALLER_PATH="$PATH"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

TARGET_CHANNEL="${BUSHEL_CHANNEL:-}"
RUN_SETUP=false
SKIP_DEPS=false
FORCE_CONFIG=false
REPO_URL="${BUSHEL_REPO_URL:-https://github.com/AndyG-0/bushel.git}"
MANIFEST_URL="${BUSHEL_MANIFEST_URL:-https://andyg-0.github.io/bushel/channels.json}"

FORWARD_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --channel|-c)
            if [[ -n "${2:-}" ]]; then
                TARGET_CHANNEL="$2"
                shift 2
            else
                echo "❌ Error: --channel requires a channel name (stable, test, or edge)." >&2
                exit 1
            fi
            ;;
        --setup|--full)
            RUN_SETUP=true
            shift
            ;;
        --skip-deps)
            SKIP_DEPS=true
            shift
            ;;
        --force-config)
            FORCE_CONFIG=true
            shift
            ;;
        --repo-url)
            if [[ -n "${2:-}" ]]; then
                REPO_URL="$2"
                shift 2
            else
                exit 1
            fi
            ;;
        *)
            FORWARD_ARGS+=("$1")
            shift
            ;;
    esac
done

echo "🍎 Bushel — macOS Blueprint Suite Bootstrap (Non-Destructive)"
echo "============================================================="

# 1. Ensure standard ~/.local directory hierarchy exists
BUSHEL_SHARE_DIR="${BUSHEL_SHARE_DIR:-$HOME/.local/share/bushel}"
BUSHEL_STATE_DIR="${BUSHEL_STATE_DIR:-$HOME/.local/state/bushel}"
mkdir -p "$HOME/.local/bin"
mkdir -p "$HOME/.local/lib"
mkdir -p "$HOME/.local/etc"
mkdir -p "$HOME/.local/share/man"
mkdir -p "$BUSHEL_SHARE_DIR/reports"
mkdir -p "$BUSHEL_SHARE_DIR/channels"
mkdir -p "$BUSHEL_STATE_DIR/logs"

if [[ "$SKIP_DEPS" == "false" ]]; then
    # 2. Ensure Xcode Command Line Tools on macOS
    if [[ "$(uname -s)" == "Darwin" ]]; then
        if ! xcode-select -p &>/dev/null; then
            echo "🛠️  Xcode Command Line Tools not found. Triggering installation..."
            xcode-select --install || true
            echo "⏳ Waiting for Xcode Command Line Tools installation to complete..."
            until xcode-select -p &>/dev/null; do
                sleep 5
            done
            echo "✅ Xcode Command Line Tools installed."
        else
            echo "✅ Xcode Command Line Tools present ($(xcode-select -p))."
        fi
    fi

    # 3. Ensure Homebrew is installed (macOS)
    if [[ "$(uname -s)" == "Darwin" ]]; then
        if ! command -v brew &>/dev/null; then
            install_homebrew
        else
            echo "✅ Homebrew is already installed ($(brew --version | head -n 1))."
        fi
    fi

    # 4. Ensure Git & Python3 are available
    if ! command -v git &>/dev/null; then
        echo "📦 Installing Git via Homebrew..."
        brew install git
    fi

    # Apple's Command Line Tools ship an older Python; Bushel needs 3.11 or newer
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' &>/dev/null; then
        echo "🐍 Installing Python via Homebrew..."
        brew install python
    fi

    # 5. Ensure Ansible is installed
    if ! command -v ansible-playbook &>/dev/null; then
        echo "📦 Installing Ansible via Homebrew..."
        brew install ansible
    else
        echo "✅ Ansible is already installed ($(ansible --version | head -n 1))."
    fi
fi

# 6. Determine whether bootstrap is running from a local repository checkout or via curl | bash
LOCAL_REPO_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" ]] && [[ -f "${BASH_SOURCE[0]}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    CANDIDATE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
    if [[ -f "$CANDIDATE_ROOT/bushel" ]] && [[ -f "$CANDIDATE_ROOT/playbooks/site.yml" ]]; then
        LOCAL_REPO_DIR="$CANDIDATE_ROOT"
    fi
fi

# Resolve target channel (default: read from local group_vars/all.yml if present, else stable)
if [[ -z "$TARGET_CHANNEL" ]]; then
    if [[ -n "$LOCAL_REPO_DIR" ]] && [[ -f "$LOCAL_REPO_DIR/group_vars/all.yml" ]]; then
        DETECTED_CH="$(grep -E '^release_channel:' "$LOCAL_REPO_DIR/group_vars/all.yml" | head -n 1 | sed -E 's/release_channel:[[:space:]]*["'\'']?([a-zA-Z0-9_-]+)["'\'']?.*/\1/' || true)"
        if [[ "$DETECTED_CH" == "stable" ]] || [[ "$DETECTED_CH" == "test" ]] || [[ "$DETECTED_CH" == "edge" ]]; then
            TARGET_CHANNEL="$DETECTED_CH"
        fi
    fi
fi
if [[ -z "$TARGET_CHANNEL" ]]; then
    TARGET_CHANNEL="stable"
fi

case "$TARGET_CHANNEL" in
    stable|test|edge) ;;
    *)
        echo "❌ Invalid channel '$TARGET_CHANNEL'. Must be one of: stable, test, edge." >&2
        exit 1
        ;;
esac

CHANNEL_INSTALL_DIR="$BUSHEL_SHARE_DIR/channels/$TARGET_CHANNEL"
ACTIVE_CHANNEL_FILE="$BUSHEL_SHARE_DIR/active_channel"

echo "📡 Configuring isolated channel installation: $TARGET_CHANNEL ($CHANNEL_INSTALL_DIR)"

# Settings live in settings.yml, outside the release. Older installs saved them into the tracked
# group_vars/all.yml: keep that file and the version it was based on, so the edits can be moved.
BACKUP_VARS=""
BASE_VARS=""
INSTALLED_VARS="$CHANNEL_INSTALL_DIR/group_vars/all.yml"
if [[ "$FORCE_CONFIG" == "false" ]] && [[ -f "$INSTALLED_VARS" ]]; then
    if [[ -d "$CHANNEL_INSTALL_DIR/.git" ]]; then
        BASE_VARS="$(mktemp)"
        if ! git -C "$CHANNEL_INSTALL_DIR" show HEAD:group_vars/all.yml > "$BASE_VARS" 2>/dev/null; then
            rm -f "$BASE_VARS"
            BASE_VARS=""
        fi
    fi
    if [[ -z "$BASE_VARS" ]] || ! cmp -s "$BASE_VARS" "$INSTALLED_VARS"; then
        BACKUP_VARS="$(mktemp)"
        cp "$INSTALLED_VARS" "$BACKUP_VARS"
    fi
fi

if [[ -n "$LOCAL_REPO_DIR" ]]; then
    # Install pre-commit hook in local development repository if .git/hooks exists
    chmod +x "$LOCAL_REPO_DIR/bushel" "$LOCAL_REPO_DIR/scripts/check_sensitive.py" "$LOCAL_REPO_DIR/scripts/pre-commit.hook"
    if [[ -d "$LOCAL_REPO_DIR/.git/hooks" ]]; then
        cp "$LOCAL_REPO_DIR/scripts/pre-commit.hook" "$LOCAL_REPO_DIR/.git/hooks/pre-commit"
        chmod +x "$LOCAL_REPO_DIR/.git/hooks/pre-commit"
        echo "🔒 Installed Git pre-commit security hook in local workspace"
    fi

    # Copy repository into the isolated channel folder unless already running from that exact folder
    REAL_LOCAL="$(cd "$LOCAL_REPO_DIR" && pwd -P)"
    mkdir -p "$CHANNEL_INSTALL_DIR"
    REAL_TARGET="$(cd "$CHANNEL_INSTALL_DIR" && pwd -P)"
    if [[ "$REAL_LOCAL" != "$REAL_TARGET" ]]; then
        if command -v rsync &>/dev/null; then
            rsync -a --delete \
                --exclude='.bushel' \
                --exclude='__pycache__' \
                --exclude='*.pyc' \
                --exclude='.DS_Store' \
                "$LOCAL_REPO_DIR/" "$CHANNEL_INSTALL_DIR/"
        else
            rm -rf "${CHANNEL_INSTALL_DIR:?}/"*
            cp -R "$LOCAL_REPO_DIR/." "$CHANNEL_INSTALL_DIR/"
            rm -rf "$CHANNEL_INSTALL_DIR/.bushel"
        fi
        echo "📂 Synced repository to isolated channel directory: $CHANNEL_INSTALL_DIR"
    fi
else
    # Remote bootstrap (e.g. curl -fsSL .../bootstrap.sh | bash)
    TARGET_TAG=""
    if command -v python3 &>/dev/null; then
        TARGET_TAG="$(python3 -c "
import json, urllib.request
try:
    req = urllib.request.Request('$MANIFEST_URL', headers={'User-Agent': 'bushel-bootstrap/1.0'})
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read().decode('utf-8'))
        print(data.get('channels', {}).get('$TARGET_CHANNEL', {}).get('tag', ''))
except Exception:
    pass
" 2>/dev/null || true)"
    fi

    if [[ -d "$CHANNEL_INSTALL_DIR/.git" ]]; then
        echo "🔄 Updating existing channel repository in $CHANNEL_INSTALL_DIR..."
        git -C "$CHANNEL_INSTALL_DIR" fetch --tags --quiet || true
    else
        echo "📥 Cloning Bushel repository into $CHANNEL_INSTALL_DIR..."
        rm -rf "$CHANNEL_INSTALL_DIR"
        mkdir -p "$(dirname "$CHANNEL_INSTALL_DIR")"
        if ! git clone --quiet "$REPO_URL" "$CHANNEL_INSTALL_DIR"; then
            echo "❌ Could not clone $REPO_URL (set BUSHEL_REPO_URL to override)." >&2
            exit 1
        fi
    fi

    if [[ -n "$TARGET_TAG" ]]; then
        if git -C "$CHANNEL_INSTALL_DIR" rev-parse -q --verify "refs/tags/$TARGET_TAG" &>/dev/null; then
            # The edited settings file is saved above (or --force-config discards it)
            git -C "$CHANNEL_INSTALL_DIR" checkout --quiet HEAD -- group_vars/all.yml || true
            if ! git -C "$CHANNEL_INSTALL_DIR" checkout --quiet "$TARGET_TAG"; then
                if [[ -n "$BACKUP_VARS" ]]; then
                    cp "$BACKUP_VARS" "$INSTALLED_VARS"
                fi
                echo "❌ Could not update $CHANNEL_INSTALL_DIR to $TARGET_TAG: it has local changes (see above)." >&2
                echo "💡 Commit or discard them there (git status), then run this again." >&2
                exit 1
            fi
            echo "🏷️  Checked out channel '$TARGET_CHANNEL' tag: $TARGET_TAG"
        fi
    fi
fi

# Save user settings outside the release, so the checkout stays clean and can be updated
SETTINGS_TOOL="$CHANNEL_INSTALL_DIR/cli/user_settings.py"
if [[ -f "$SETTINGS_TOOL" ]] && command -v python3 &>/dev/null; then
    if [[ "$FORCE_CONFIG" == "true" ]]; then
        BUSHEL_ENV=global python3 "$SETTINGS_TOOL" reset
    elif [[ -n "$BACKUP_VARS" ]]; then
        BUSHEL_ENV=global python3 "$SETTINGS_TOOL" migrate --live "$BACKUP_VARS" --base "${BASE_VARS:-$INSTALLED_VARS}"
    fi
    BUSHEL_ENV=global python3 "$SETTINGS_TOOL" set release_channel "$TARGET_CHANNEL"
else
    # Releases before settings.yml keep their settings in group_vars/all.yml
    if [[ -n "$BACKUP_VARS" ]]; then
        cp "$BACKUP_VARS" "$INSTALLED_VARS"
    fi
    if [[ -f "$INSTALLED_VARS" ]] && command -v python3 &>/dev/null; then
        PYTHONPATH="$CHANNEL_INSTALL_DIR/cli" python3 -c "
from channel_manager import update_channel_settings
update_channel_settings(channel='$TARGET_CHANNEL', vars_file='$INSTALLED_VARS')
"
    fi
fi
rm -f "$BACKUP_VARS" "$BASE_VARS"

chmod +x "$CHANNEL_INSTALL_DIR/bushel" \
         "$CHANNEL_INSTALL_DIR/scripts/bootstrap.sh" \
         "$CHANNEL_INSTALL_DIR/scripts/run_cleanup.sh" \
         "$CHANNEL_INSTALL_DIR/scripts/generate_html_report.py" \
         "$CHANNEL_INSTALL_DIR/scripts/check_sensitive.py" \
         "$CHANNEL_INSTALL_DIR/scripts/pre-commit.hook"

# Record active channel for the global CLI
printf "%s\n" "$TARGET_CHANNEL" > "$ACTIVE_CHANNEL_FILE"

# 7. Install standalone `bushel` wrapper into ~/.local/bin/bushel (NOT a symlink to dev repo)
rm -f "$HOME/.local/bin/bushel"
cat << 'EOF' > "$HOME/.local/bin/bushel"
#!/usr/bin/env bash
# Standalone global Bushel CLI entrypoint (managed by bootstrap.sh)
# Dispatches to the active release channel in ~/.local/share/bushel/channels/<channel>
# so local repository development remains completely isolated.
set -e

BUSHEL_SHARE_DIR="${BUSHEL_SHARE_DIR:-$HOME/.local/share/bushel}"
ACTIVE_CHANNEL_FILE="$BUSHEL_SHARE_DIR/active_channel"

if [[ -n "${BUSHEL_CHANNEL:-}" ]]; then
    CHANNEL="$BUSHEL_CHANNEL"
elif [[ -f "$ACTIVE_CHANNEL_FILE" ]]; then
    CHANNEL="$(tr -d '[:space:]' < "$ACTIVE_CHANNEL_FILE")"
else
    CHANNEL="stable"
fi
[[ -z "$CHANNEL" ]] && CHANNEL="stable"

CHANNEL_DIR="$BUSHEL_SHARE_DIR/channels/$CHANNEL"
if [[ ! -x "$CHANNEL_DIR/bushel" ]]; then
    echo "❌ Bushel channel '$CHANNEL' is not installed at $CHANNEL_DIR" >&2
    echo "💡 Run 'bootstrap.sh --channel $CHANNEL' to initialize this channel." >&2
    exit 1
fi

export BUSHEL_ENV="global"
export BUSHEL_CHANNEL="$CHANNEL"
export BUSHEL_STATE_DIR="${BUSHEL_STATE_DIR:-$HOME/.local/state/bushel}"
export BUSHEL_REPORTS_DIR="${BUSHEL_REPORTS_DIR:-$HOME/.local/share/bushel/reports}"
exec "$CHANNEL_DIR/bushel" "$@"
EOF
chmod +x "$HOME/.local/bin/bushel"
echo "🔗 Installed standalone global CLI launcher: $HOME/.local/bin/bushel (active channel: $TARGET_CHANNEL)"
add_to_login_path

# 8. Install Ansible Galaxy Collections if ansible-galaxy is available
if [[ "$SKIP_DEPS" == "false" ]] && [[ -f "$CHANNEL_INSTALL_DIR/requirements.yml" ]] && command -v ansible-galaxy &>/dev/null; then
    echo "📦 Installing Ansible Galaxy collections from requirements.yml..."
    ansible-galaxy collection install -r "$CHANNEL_INSTALL_DIR/requirements.yml" --upgrade
fi

# 9. Run Full Setup Playbook ONLY if --setup or --full flag was explicitly passed
if [[ "$RUN_SETUP" == "true" ]]; then
    echo "🚀 Running initial macOS Blueprint Setup playbook (channel: $TARGET_CHANNEL)..."
    if [[ ! -t 0 ]] && can_prompt; then
        "$HOME/.local/bin/bushel" setup "${FORWARD_ARGS[@]}" < /dev/tty
    else
        "$HOME/.local/bin/bushel" setup "${FORWARD_ARGS[@]}"
    fi
fi

echo "============================================================="
echo "✅ Bootstrap complete!"
echo "   • Global CLI   : bushel (runs channel '$TARGET_CHANNEL' from $CHANNEL_INSTALL_DIR)"
if [[ -n "$LOCAL_REPO_DIR" ]]; then
    echo "   • Local Dev CLI: ./bushel (isolated to $LOCAL_REPO_DIR)"
fi
echo "   • Launch TUI   : bushel"
echo "   • Launch GUI   : bushel gui"
echo "   • Check Status : bushel status"
if [[ ":$CALLER_PATH:" != *":$HOME/.local/bin:"* ]]; then
    echo ""
    echo "👉 To use bushel in this window, run the line below. New Terminal windows don't need it."
    echo "   export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
}

main "$@"
