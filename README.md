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

## Simplest mode (recommended): upload on session end only

For the **simplest setup**, configure hooks so cc-logger uploads the **current session transcript**
to S3 when the session terminates (Claude Code `SessionEnd` hook).

- **How it works**: Claude Code provides `transcript_path` to hooks on stdin; `cc-logger-hook stream-flush`
  uploads that exact `.jsonl` and the `<session_id>/` folder contents.
- **No fallback**: if `transcript_path` is missing, `stream-flush` skips upload (to avoid uploading the wrong session).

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
            "command": "/ABSOLUTE/PATH/TO/cc-logger-hook stream-flush"
          }
        ]
      }
    ]
  }
}
```

</details>
