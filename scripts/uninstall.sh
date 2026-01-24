#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"

if command -v uv >/dev/null 2>&1; then
  uv tool uninstall cc-logger >/dev/null 2>&1 || true
fi

rm -f "$BIN_HOME/cc-logger" "$BIN_HOME/claude"
rm -rf "$HOME/.config/cclogger"

echo "Uninstalled cc-logger."
echo ""
echo "Remove the '# cc-logger' block from your shell startup file (e.g. ~/.zshrc)."
