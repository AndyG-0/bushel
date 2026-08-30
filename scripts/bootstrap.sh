#!/usr/bin/env bash
set -e

echo "🍎 macOS Ansible Suite Bootstrap"
echo "================================="

# Ensure Homebrew
if ! command -v brew &>/dev/null; then
    echo "❌ Homebrew is required but not found in PATH."
    echo "Please install Homebrew from https://brew.sh first."
    exit 1
fi

# Ensure Ansible
if ! command -v ansible-playbook &>/dev/null; then
    echo "📦 Installing Ansible via Homebrew..."
    brew install ansible
else
    echo "✅ Ansible is already installed ($(ansible --version | head -n 1))."
fi

# Install Galaxy Collections
echo "📦 Installing Ansible Galaxy collections from requirements.yml..."
ansible-galaxy collection install -r requirements.yml --upgrade

echo "================================="
echo "✅ Bootstrap complete! You can now run './run.sh' or 'make tui'."
