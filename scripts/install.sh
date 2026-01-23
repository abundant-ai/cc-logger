#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
export XDG_BIN_HOME="$BIN_HOME"

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "Installing cc-logger..."
uv tool install --force "git+ssh://git@github.com/abundant-ai/cc-logger.git@main"

append_block() {
  file="$1"
  [ -f "$file" ] || touch "$file"
  if grep -q "cc-logger" "$file"; then
    return 0
  fi
  cat >> "$file" <<'EOF'
# cc-logger
export PATH="$HOME/.local/bin:$PATH"
unset -f claude 2>/dev/null || true
unalias claude 2>/dev/null || true
EOF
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
