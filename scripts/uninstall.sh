#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"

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

if command -v uv >/dev/null 2>&1; then
  uv tool uninstall cc-logger >/dev/null 2>&1 || true
fi

rm -f "$BIN_HOME/cc-logger" "$BIN_HOME/claude"
rm -rf "$HOME/.config/cclogger"

# Clean up any startup files we might have modified.
remove_cc_logger_block "$HOME/.zshrc"
remove_cc_logger_block "$HOME/.bashrc"
remove_cc_logger_block "$HOME/.bash_profile"
remove_cc_logger_block "$HOME/.profile"

echo "Uninstalled cc-logger."
