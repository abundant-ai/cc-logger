#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
CLAUDE_SETTINGS_FILE="$HOME/.claude/settings.json"

remove_cc_logger_block() {
  file="$1"
  [ -f "$file" ] || return 0

  tmp="${file}.cclogger.tmp.$$"
  # Remove:
  #   # cc-logger
  #   export PATH="...:$PATH"
  #   unset -f claude ...
  #   unalias claude ...
  # and also a following CC_LOGGER_REAL_CLAUDE export if present.
  awk -f - "$file" >"$tmp" <<'AWK' && mv "$tmp" "$file" || rm -f "$tmp"
BEGIN { skip = 0 }
/^[[:space:]]*# cc-logger[[:space:]]*$/ { skip = 1; next }
skip == 1 {
  if ($0 ~ /^[[:space:]]*export PATH=.*\$PATH.*$/) { next }
  if ($0 ~ /^[[:space:]]*unset -f claude( |$)/) { next }
  if ($0 ~ /^[[:space:]]*unalias claude( |$)/) { next }
  if ($0 ~ /^[[:space:]]*export CC_LOGGER_REAL_CLAUDE=/) { next }
  # stop skipping once we hit a line that isn't part of our block
  skip = 0
}
{ print }
AWK
}

# Remove cc-logger hooks from Claude settings.json
remove_hooks() {
  [ -f "$CLAUDE_SETTINGS_FILE" ] || return 0

  if command -v jq >/dev/null 2>&1; then
    # Use jq to remove cc-logger hooks
    UPDATED=$(jq '
      if .hooks then
        .hooks |= with_entries(
          .value |= map(
            select(
              .hooks | not or
              (.hooks | map(.command // "" | contains("cc-logger")) | any | not)
            )
          )
        ) |
        # Remove empty hook arrays
        with_entries(select(.value | length > 0))
      else .
      end |
      # Remove hooks key if empty
      if .hooks == {} then del(.hooks) else . end
    ' "$CLAUDE_SETTINGS_FILE")
    echo "$UPDATED" > "$CLAUDE_SETTINGS_FILE"
    echo "Removed cc-logger hooks from $CLAUDE_SETTINGS_FILE"
  elif command -v python3 >/dev/null 2>&1; then
    python3 << PYEOF
import json
import os

settings_file = "$CLAUDE_SETTINGS_FILE"
if not os.path.exists(settings_file):
    exit(0)

with open(settings_file, 'r') as f:
    try:
        settings = json.load(f)
    except json.JSONDecodeError:
        exit(0)

if 'hooks' not in settings:
    exit(0)

# Remove any hook configs that contain cc-logger commands
for hook_type in list(settings['hooks'].keys()):
    settings['hooks'][hook_type] = [
        config for config in settings['hooks'][hook_type]
        if not any(
            'cc-logger' in h.get('command', '')
            for h in config.get('hooks', [])
        )
    ]
    # Remove empty hook type
    if not settings['hooks'][hook_type]:
        del settings['hooks'][hook_type]

# Remove hooks key if empty
if not settings['hooks']:
    del settings['hooks']

with open(settings_file, 'w') as f:
    json.dump(settings, f, indent=2)

print(f"Removed cc-logger hooks from {settings_file}")
PYEOF
  else
    echo "WARNING: jq and python3 not found. Please manually remove cc-logger hooks from $CLAUDE_SETTINGS_FILE"
  fi
}

# Stop the daemon if it's running
stop_daemon() {
  PID_FILE="$HOME/.config/cclogger/daemon.pid"
  if [ -f "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE" 2>/dev/null)
    if [ -n "$PID" ]; then
      if kill -0 "$PID" 2>/dev/null; then
        echo "Stopping daemon (PID: $PID)..."
        kill "$PID" 2>/dev/null || true
        sleep 1
        # Force kill if still running
        if kill -0 "$PID" 2>/dev/null; then
          kill -9 "$PID" 2>/dev/null || true
        fi
      fi
    fi
    rm -f "$PID_FILE"
  fi
}

echo "Uninstalling cc-logger..."

# Stop the daemon first
stop_daemon

# Remove hooks from Claude settings
remove_hooks

if command -v uv >/dev/null 2>&1; then
  uv tool uninstall cc-logger >/dev/null 2>&1 || true
fi

rm -f "$BIN_HOME/cc-logger" "$BIN_HOME/claude" "$BIN_HOME/cc-logger-hook"
rm -rf "$HOME/.config/cclogger"

# Clean up any startup files we might have modified.
remove_cc_logger_block "$HOME/.zshrc"
remove_cc_logger_block "$HOME/.bashrc"
remove_cc_logger_block "$HOME/.bash_profile"
remove_cc_logger_block "$HOME/.profile"

echo ""
echo "Uninstalled cc-logger."
echo ""
echo "Note: Your Claude Code logs in ~/.claude/projects/ have been preserved."
