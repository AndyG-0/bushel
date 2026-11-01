#!/usr/bin/env bash
# Brand-New MacBook Zero-to-Hero Bootstrap Script
set -e

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/opt/podman/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

echo "🍎 macOS Ansible Suite - Zero-to-Hero Bootstrap"
echo "================================================"

# 1. Ensure standard ~/.local directory hierarchy exists
mkdir -p "$HOME/.local/bin"
mkdir -p "$HOME/.local/lib"
mkdir -p "$HOME/.local/etc"
mkdir -p "$HOME/.local/share/man"
mkdir -p "$HOME/.local/share/mac-os-setup/reports"
mkdir -p "$HOME/.local/state/mac-os-setup/logs"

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

# 3. Ensure Homebrew is installed
if ! command -v brew &>/dev/null; then
    echo "🍺 Homebrew not found. Installing Homebrew non-interactively..."
    NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    if [[ -x "/opt/homebrew/bin/brew" ]]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [[ -x "/usr/local/bin/brew" ]]; then
        eval "$(/usr/local/bin/brew shellenv)"
    fi
else
    echo "✅ Homebrew is already installed ($(brew --version | head -n 1))."
fi

# 4. Ensure Git & Python3 are available
if ! command -v git &>/dev/null; then
    echo "📦 Installing Git via Homebrew..."
    brew install git
fi

if ! command -v python3 &>/dev/null; then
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

# 6. Install Ansible Galaxy Collections & Link `bushel` CLI into ~/.local/bin
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$WORKSPACE_DIR" || exit 1

chmod +x "$WORKSPACE_DIR/bushel" "$WORKSPACE_DIR/scripts/check_sensitive.py" "$WORKSPACE_DIR/scripts/pre-commit.hook"
ln -sf "$WORKSPACE_DIR/bushel" "$HOME/.local/bin/bushel"
echo "🔗 Installed CLI command: $HOME/.local/bin/bushel -> $WORKSPACE_DIR/bushel"

if [[ -d "$WORKSPACE_DIR/.git/hooks" ]]; then
    cp "$WORKSPACE_DIR/scripts/pre-commit.hook" "$WORKSPACE_DIR/.git/hooks/pre-commit"
    chmod +x "$WORKSPACE_DIR/.git/hooks/pre-commit"
    echo "🔒 Installed Git pre-commit security hook (.git/hooks/pre-commit)"
fi

if [[ -f "requirements.yml" ]]; then
    echo "📦 Installing Ansible Galaxy collections from requirements.yml..."
    ansible-galaxy collection install -r requirements.yml --upgrade
fi

# 7. Run Full Setup Playbook if --full or --setup flag is passed
if [[ "${1:-}" == "--setup" ]] || [[ "${1:-}" == "--full" ]]; then
    echo "🚀 Running initial macOS Blueprint Setup playbook..."
    ./bushel setup "${@:2}"
fi

echo "================================================"
echo "✅ Bootstrap complete! Run 'bushel' for TUI, 'bushel gui' for GUI, or 'bushel --help' for CLI."
