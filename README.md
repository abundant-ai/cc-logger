# Claude-Code Logger

> Collect Claude Code logs automatically.

## Install

```bash
git clone git@github.com:abundant-ai/cc-logger.git
cd cc-logger
sh ./scripts/install.sh
```

Authenticate:

```bash
cc-logger auth
```

## Instructions

Run Claude normally:

```bash
claude "your task"
```

Logs are uploaded automatically after each run.

## Supported Environments

cc-logger supports sessions from:

- **Claude Code CLI** (`claude` command)
- **Claude Code VSCode Extension**
- **Claude Code Desktop App**

All environments share the same configuration (`~/.claude/settings.json`) and write to the same directory (`~/.claude/projects/`), which cc-logger monitors via hooks.

**Note:** The shim-based approach only intercepts CLI invocations. The hooks-based integration (configured during install) works across all environments.

## Uninstall

```bash
sh ./scripts/uninstall.sh
```

## Troubleshooting / verify setup

- Verify the shim is active (default install location is `~/.local/bin`, or `$XDG_BIN_HOME` if you set it):

```bash
type -a claude
```

You should see `~/.local/bin/claude` (or `$XDG_BIN_HOME/claude`) first, and you should see `running cc-logger` at the start of each Claude session.

- If `type -a claude` shows a shell alias/function, remove it or restart your shell (the installer adds `unalias` / `unset -f` in your startup file).

- If `type -a claude` does not show `~/.local/bin/claude` (or `$XDG_BIN_HOME/claude`) first, add this to your shell startup file and restart your shell:

```bash
export PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$PATH"
```

- If the shim runs but you see `ERROR: could not find the real \`claude\` binary`, set `CC_LOGGER_REAL_CLAUDE` to the full path of your original Claude binary.
  - Important: **do not** set `CC_LOGGER_REAL_CLAUDE="$HOME/.local/bin/claude"` (that path is the shim and can recurse).
  - If you installed Claude Code into `~/.local/bin`, the installer may have moved your original binary to `~/.local/bin/claude.real`.

Example (Homebrew on macOS):

```bash
export CC_LOGGER_REAL_CLAUDE="/opt/homebrew/bin/claude"
```