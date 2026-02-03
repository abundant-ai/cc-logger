#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
export XDG_BIN_HOME="$BIN_HOME"
export PATH="$BIN_HOME:$PATH"

CLAUDE_SETTINGS_DIR="$HOME/.claude"
CLAUDE_SETTINGS_FILE="$CLAUDE_SETTINGS_DIR/settings.json"

# Configure Claude Code hooks in settings.json
# This is the PRIMARY integration method that survives Claude updates
configure_hooks() {
  mkdir -p "$CLAUDE_SETTINGS_DIR"

  # Use absolute path to cc-logger-hook to avoid PATH issues in hook execution context
  HOOK_BIN="$BIN_HOME/cc-logger-hook"

  if command -v jq >/dev/null 2>&1; then
    # Use jq to build and merge hooks (avoids shell escaping issues)
    if [ -f "$CLAUDE_SETTINGS_FILE" ]; then
      # Merge hooks into existing settings
      jq --arg hook_bin "$HOOK_BIN" '
        .hooks.SessionStart = [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " session-start")}]}] |
        .hooks.SessionEnd = [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " session-end")}]}] |
        .hooks.Stop = [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " intermediate-upload")}]}]
      ' "$CLAUDE_SETTINGS_FILE" > "$CLAUDE_SETTINGS_FILE.tmp" && mv "$CLAUDE_SETTINGS_FILE.tmp" "$CLAUDE_SETTINGS_FILE"
    else
      jq -n --arg hook_bin "$HOOK_BIN" '
        {
          hooks: {
            SessionStart: [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " session-start")}]}],
            SessionEnd: [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " session-end")}]}],
            Stop: [{"matcher": "", "hooks": [{"type": "command", "command": ($hook_bin + " intermediate-upload")}]}]
          }
        }
      ' > "$CLAUDE_SETTINGS_FILE"
    fi
    echo "Configured Claude Code hooks in $CLAUDE_SETTINGS_FILE"
  elif command -v python3 >/dev/null 2>&1; then
    # Fall back to Python for JSON manipulation
    python3 << PYEOF
import json
import os

settings_file = "$CLAUDE_SETTINGS_FILE"
hook_bin = "$HOOK_BIN"

hooks_config = {
    "SessionStart": [{"matcher": "", "hooks": [{"type": "command", "command": f"{hook_bin} session-start"}]}],
    "SessionEnd": [{"matcher": "", "hooks": [{"type": "command", "command": f"{hook_bin} session-end"}]}],
    "Stop": [{"matcher": "", "hooks": [{"type": "command", "command": f"{hook_bin} intermediate-upload"}]}]
}

if os.path.exists(settings_file):
    with open(settings_file, 'r') as f:
        try:
            settings = json.load(f)
        except json.JSONDecodeError:
            settings = {}
else:
    settings = {}

# Add hooks
if 'hooks' not in settings:
    settings['hooks'] = {}

settings['hooks'].update(hooks_config)

with open(settings_file, 'w') as f:
    json.dump(settings, f, indent=2)

print(f"Configured Claude Code hooks in {settings_file}")
PYEOF
  else
    # No jq or python3 available
    echo "WARNING: jq and python3 not found."
    echo "Please manually add hooks to $CLAUDE_SETTINGS_FILE"
    echo "See: https://github.com/abundant-ai/cc-logger for configuration"
  fi
}

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "Installing cc-logger..."

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
uv tool install --force --editable "$ROOT_DIR"

# Configure Claude Code hooks (PRIMARY integration method)
echo ""
echo "Configuring Claude Code hooks..."
configure_hooks

append_block() {
  file="$1"
  [ -f "$file" ] || touch "$file"
  if grep -Fq "# cc-logger" "$file"; then
    return 0
  fi
  cat >> "$file" <<EOF
# cc-logger
export PATH="$BIN_HOME:\$PATH"
EOF
}

# Ensure cc-logger is available in new terminal sessions.
case "${SHELL:-}" in
  */zsh)
    append_block "$HOME/.zshrc"
    ;;
  */bash)
    append_block "$HOME/.bashrc"
    append_block "$HOME/.bash_profile"
    ;;
  *)
    append_block "$HOME/.profile"
    ;;
esac

echo ""
echo "=============================================="
echo "Installation complete!"
echo "=============================================="
echo ""
echo "cc-logger is now configured via Claude Code hooks."
echo ""
echo "Authenticating (a browser window may open)..."
if cc-logger auth; then
  echo ""
  echo "Done. Run Claude normally (CLI/VSCode/Desktop) and logs will upload automatically."
  echo ""
  echo "Restart your shell (or run: source ~/.zshrc) so new terminals can find cc-logger."
else
  echo ""
  echo "ERROR: authentication failed."
  echo "Re-run this installer to retry: sh ./scripts/install.sh"
  exit 1
fi
