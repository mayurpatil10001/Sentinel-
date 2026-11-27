#!/usr/bin/env bash
# scripts/install_hooks.sh
# =========================
# Installs the project's git hooks from .github/hooks/ into .git/hooks/.
#
# Usage:
#   bash scripts/install_hooks.sh
#
# This script is idempotent — running it multiple times is safe.
# It must be run once per clone to activate the pre-commit credential scanner.
#
# Why not use core.hooksPath?
#   core.hooksPath is a git config option that works for a single developer
#   but is NOT set automatically on clone. Copying the hook to .git/hooks/
#   is more explicit and easier to verify.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
HOOKS_SRC_DIR="$REPO_ROOT/.github/hooks"
HOOKS_DST_DIR="$REPO_ROOT/.git/hooks"

if [ ! -d "$HOOKS_DST_DIR" ]; then
    echo "Error: .git/hooks directory not found. Are you in a git repository?"
    exit 1
fi

if [ ! -d "$HOOKS_SRC_DIR" ]; then
    echo "Error: .github/hooks directory not found at $HOOKS_SRC_DIR"
    exit 1
fi

INSTALLED=0

for src in "$HOOKS_SRC_DIR"/*; do
    hook_name="$(basename "$src")"
    dst="$HOOKS_DST_DIR/$hook_name"
    cp "$src" "$dst"
    chmod +x "$dst"
    echo "✓ Installed: $hook_name → $dst"
    INSTALLED=$((INSTALLED + 1))
done

if [ "$INSTALLED" -eq 0 ]; then
    echo "No hooks found in $HOOKS_SRC_DIR"
    exit 1
fi

echo ""
echo "✓ $INSTALLED hook(s) installed. They will run on the next git commit."
echo "  To verify: ls -la .git/hooks/"
