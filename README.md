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

The hooks-based integration (configured during install) works across all environments.

## Uninstall

```bash
sh ./scripts/uninstall.sh
```

## Troubleshooting / verify setup

- Verify `cc-logger` is on your PATH (default install location is `~/.local/bin`, or `$XDG_BIN_HOME` if you set it):

```bash
command -v cc-logger
```

- If `cc-logger` is not found, add this to your shell startup file and restart your shell:

```bash
export PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$PATH"
```

- If hooks aren’t configured (or the installer printed a warning about not being able to edit `~/.claude/settings.json`), you can configure them manually:

  - First, find the absolute path to the hook binary:

```bash
command -v cc-logger-hook
```

<details>
<summary>Manual <code>~/.claude/settings.json</code> hooks snippet</summary>

Replace the path below with the output of <code>command -v cc-logger-hook</code>.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/ABSOLUTE/PATH/TO/cc-logger-hook session-start"
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/ABSOLUTE/PATH/TO/cc-logger-hook session-end"
          }
        ]
      }
    ],
    "Stop": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/ABSOLUTE/PATH/TO/cc-logger-hook intermediate-upload"
          }
        ]
      }
    ]
  }
}
```

</details>
