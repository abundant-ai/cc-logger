# cc-logger

> This tool uploads your local Claude Code logs automatically.

This tool allows you to run claude code as you normally would, while collecting logs. Uploads happen automatically after each run.

## Install

```bash
brew install uv
# Pin tool executables to ~/.local/bin (overrides any existing XDG_BIN_HOME)
XDG_BIN_HOME="$HOME/.local/bin" uv tool install --force "git+ssh://git@github.com/abundant-ai/cc-logger.git@main"
source <("$HOME/.local/bin/cc-logger" shell-fix)
cc-logger auth
```

Make it permanent: add this to your shell startup file (`~/.zshrc` on macOS, or `~/.bashrc` / `~/.bash_profile` for bash):

```bash
# cc-logger
export PATH="$HOME/.local/bin:$PATH"
unset -f claude 2>/dev/null || true
unalias claude 2>/dev/null || true
```
## Daily use

Run Claude normally:

```bash
claude "your task"
```

Uploads happen automatically after each run.

## Troubleshooting

- Verify the shim is active:

```bash
which claude
which -a claude
```

- Re-auth if needed:

```bash
cc-logger auth
```

