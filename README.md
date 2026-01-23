# cc-logger

> This tool uploads your local Claude Code logs automatically.

This tool allows you to run claude code as you normally would, while collecting logs. Uploads happen automatically after each run.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/abundant-ai/cc-logger/main/scripts/install.sh | sh
```

The install script adds this to your shell startup file (`~/.zshrc` on macOS, or `~/.bashrc` / `~/.bash_profile` for bash). If you prefer to do it manually, add:

```bash
# cc-logger
export PATH="$HOME/.local/bin:$PATH"
unset -f claude 2>/dev/null || true
unalias claude 2>/dev/null || true
```

Then authenticate once:

```bash
cc-logger auth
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
