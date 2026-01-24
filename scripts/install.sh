#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
export XDG_BIN_HOME="$BIN_HOME"
ORIG_PATH="${PATH:-}"
export PATH="$BIN_HOME:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "Installing cc-logger..."

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
uv tool install --force --editable "$ROOT_DIR"

REAL_CLAUDE=""
CLAUDE_CANDIDATES=""
CLAUDE_COUNT=0

add_candidate() {
  p="$1"
  [ -n "$p" ] || return 0
  [ -x "$p" ] || return 0
  [ ! -d "$p" ] || return 0
  case "$CLAUDE_CANDIDATES" in
    *"
$p
"*|"$p
"*|*"
$p"|"$p") return 0 ;;
  esac
  CLAUDE_CANDIDATES="${CLAUDE_CANDIDATES}${p}
"
  CLAUDE_COUNT=$((CLAUDE_COUNT + 1))
}

# Search original PATH excluding our install bin dir (where the shim will live).
old_ifs="${IFS:-}"
IFS=":"
for d in $ORIG_PATH; do
  [ -n "$d" ] || continue
  [ "$d" = "$BIN_HOME" ] && continue
  add_candidate "$d/claude"
done
IFS="$old_ifs"

# Common macOS locations.
add_candidate "/opt/homebrew/bin/claude"
add_candidate "/usr/local/bin/claude"
add_candidate "/usr/bin/claude"

# Choose a real claude path.
# Barebones: auto-select only if there's exactly one candidate; otherwise ask for a full path.
if [ "$CLAUDE_COUNT" -eq 1 ]; then
  REAL_CLAUDE="$(printf '%s' "$CLAUDE_CANDIDATES" | awk 'NR==1{print; exit}')"
else
  echo "Enter the full path to your real 'claude' binary (or press Enter to skip):"
  printf "> "
  IFS= read -r ans </dev/tty 2>/dev/null || IFS= read -r ans || true
  if [ -n "$ans" ] && [ -x "$ans" ] && [ ! -d "$ans" ]; then
    REAL_CLAUDE="$ans"
  fi
fi

# Don't persist weird paths.
case "$REAL_CLAUDE" in
  *\"*) REAL_CLAUDE="" ;;
esac

append_block() {
  file="$1"
  [ -f "$file" ] || touch "$file"
  if grep -Fq "# cc-logger" "$file"; then

    if [ -n "$REAL_CLAUDE" ] && ! grep -Fq "CC_LOGGER_REAL_CLAUDE=" "$file"; then
      printf '\nexport CC_LOGGER_REAL_CLAUDE="%s"\n' "$REAL_CLAUDE" >> "$file"
    fi
    return 0
  fi
  cat >> "$file" <<EOF
# cc-logger
export PATH="$BIN_HOME:\$PATH"
unset -f claude 2>/dev/null || true
unalias claude 2>/dev/null || true
EOF
  if [ -n "$REAL_CLAUDE" ]; then
    printf 'export CC_LOGGER_REAL_CLAUDE="%s"\n' "$REAL_CLAUDE" >> "$file"
  fi
}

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

echo "Done. Restart your shell, then run: cc-logger auth"
