# Claude-Code Logger

> Collect Claude Code logs automatically.

## Install

```bash
curl -fsSL -H "Authorization: Bearer $GITHUB_TOKEN" \
  https://raw.githubusercontent.com/abundant-ai/cc-logger/main/scripts/install.sh | sh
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
