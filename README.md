# cc-logger

> This tool uploads your local Claude Code logs automatically.

This tool allows you to run claude code as you normally would, while collecting logs. Uploads happen automatically after each run.

## Install

```bash
brew install uv
uv tool install "git+ssh://git@github.com/abundant-ai/cc-logger.git@main"

# Refresh your shell so it picks up the new `claude` shim (shells cache command locations):
hash -r
rehash
```

## One-time setup

### 1) Authenticate once

```bash
cc-logger auth
```

### 2) Verify Claude is configured correctly

After install, `claude` on your PATH will be the shim. Confirm `claude` resolves to the shim, and that the shim can still find the real Claude binary:

```bash
export PATH="$HOME/.local/bin:$PATH"
hash -r
rehash
which claude
which -a claude
```

You should see **two** entries:
- first: the shim
- second: the real Claude Code CLI

If you only see one entry, install/fix your Claude Code CLI so a real `claude` exists on your PATH.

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

