#!/usr/bin/env sh
set -e

BIN_HOME="${XDG_BIN_HOME:-$HOME/.local/bin}"
export XDG_BIN_HOME="$BIN_HOME"

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "Installing cc-logger..."
REPO_SSH="git+ssh://git@github.com/abundant-ai/cc-logger.git@main"
REPO_HTTPS="git+https://github.com/abundant-ai/cc-logger.git@main"
if [ -n "${GITHUB_TOKEN:-}" ]; then
  # Provide token to git without printing it or putting it in the URL.
  askpass="$(mktemp 2>/dev/null || mktemp -t cc-logger-askpass)"
  cat > "$askpass" <<'EOF'
#!/usr/bin/env sh
printf '%s\n' "$GITHUB_TOKEN"
EOF
  chmod 700 "$askpass"
  export GIT_ASKPASS="$askpass"
  export GIT_TERMINAL_PROMPT=0
  export GIT_USERNAME="oauth2"
  if ! uv tool install --force "$REPO_HTTPS"; then
    echo "Git HTTPS auth failed. Ensure GITHUB_TOKEN has repo access."
    rm -f "$askpass"
    exit 1
  fi
  rm -f "$askpass"
else
  uv tool install --force "$REPO_SSH" || uv tool install --force "$REPO_HTTPS"
fi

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
