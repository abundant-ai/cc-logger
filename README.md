## cc-logger (user guide)

This tool uploads your local Claude Code logs automatically.

### Install (recommended: pipx)

```bash
brew install pipx
pipx ensurepath
pipx install "git+ssh://git@github.com/abundant-ai/cc-logger.git@main"
```

### One-time setup

#### 1) Authenticate once

```bash
cc-logger auth
```

#### 2) Verify Claude is configured correctly

After install, `claude` on your PATH will be the shim. Confirm the shim can still find the real Claude binary:

```bash
which -a claude
```

You should see **two** entries:
- first: the shim
- second: the real Claude Code CLI

If you only see one entry, install/fix your Claude Code CLI so a real `claude` exists on your PATH.

### Daily use

Run Claude normally:

```bash
claude "your task"
```

Uploads happen automatically after each run.

### Troubleshooting

- Verify the shim is active:

```bash
which claude
which -a claude
```

- Re-auth if needed:

```bash
cc-logger auth
```

