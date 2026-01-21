# Project: Claude Code Session Logger

## Goal

Build a comprehensive logging tool that captures **real Claude Code production usage** including the full trajectory, environment state, and execution context.

**Focus: Data collection first. Task generation later.**

## Why Logging First?

We don't know what CC sessions look like yet. Before building a task generation pipeline, we need to:
1. **Collect real data**: 20-50 production CC sessions
2. **Analyze patterns**: What makes sessions interesting? What verification works?
3. **Design from data**: Build task generation based on what we actually observe

**Key insight from Terminal-Bench**: The most valuable tasks aren't just bug fixes - they're diverse, real-world problems (train a classifier, debug git issues, optimize performance, write tests). CC captures this diversity naturally because people use it for everything.

---

## What to Capture

### 1. CC Session Data

**Messages & Tool Use:**
- User prompts/instructions (full text)
- CC responses (reasoning, plans, explanations)
- Tool calls
- Tool results

**Session Metadata:**
- Unique session ID
- Start/end timestamps
- Total duration
- Number of turns (user messages)
- Number of tool calls by type
- Session outcome (success/failure/abandoned/unknown)

### 2. Environment & Repo State

**Git Context:**
- Repository path
- Remote URL (if available)
- Initial commit SHA (session start)
- Final commit SHA (session end)
- Branch name
- Git status at start/end (dirty files, staged changes)
- **Full diff**: `git diff <initial_sha> <final_sha>`
- List of files modified/created/deleted

**File System:**
- Working directory
- Project structure (file tree)
- Full file contents for modified files (before/after)
- Or store as diffs if large

**Runtime Environment:**
- Operating system
- Language/runtime versions detected:
  - Python version (if applicable)
  - Node.js version (if applicable)
  - Go/Rust/Ruby/Java versions
- Package managers detected (pip, npm, cargo, etc.)
- Key files present: `package.json`, `requirements.txt`, `Cargo.toml`, etc.
- Environment variables (sanitized)
- If this is a public repo, then these are already known

### 3. Execution Traces

**All Shell Commands:**
- Full command string
- Working directory
- Exit code
- stdout (full output)
- stderr (full output)
- Timestamp
- Duration

**Test Runs:**
- Test command used
- Which tests ran
- Pass/fail results
- Error messages
- Coverage metrics (if available)
- Timing information

**Build Commands:**
- Build commands executed
- Build success/failure
- Build artifacts created

### 4. Verification Signals

**Outcome Indicators:**
- Did tests pass initially? Finally?
- Did build succeed initially? Finally?
- Error messages before/after
- Performance metrics (if measured)
- User acceptance (did they commit? Revert?)

**Quality Signals:**
- Lines of code changed
- Number of files touched
- Complexity of changes (simple edit vs refactor)
- Evidence of exploration (multiple attempts, debugging)

---

## Deliverables

### Phase 1: Core Logger

Build a `cc-logger` CLI wrapper around Claude Code's JSON output.

**CLI Interface:**
```bash
cc-logger run "your task"      # Run with logging
cc-logger list                 # List sessions
cc-logger show <session-id>    # View details
```

**Implementation:**
1. Wrap `claude --output-format stream-json --verbose "task"`
2. Parse JSON stream from stdout
3. Capture git state before/after (commit SHA, diff)
4. Save to `~/.cc_sessions/<session_id>/`

**Output structure:**
```
~/.cc_sessions/session_2026-01-08_143022/
  session.jsonl       # Conversation + tool calls
  metadata.json       # Duration, stats, outcome
  git_state.json      # Commits, diffs, files changed
  environment.json    # Detected runtime/languages
```

**Validation:** Test on 2-3 simple tasks. Can you replay what happened from the logs?

### Phase 2: Implementation Details

**Key insight:** Claude Code already has structured output flags! See [CLI reference](https://code.claude.com/docs/en/cli-reference).

Use: `--output-format stream-json --verbose`

This gives you messages, tool calls, and results in JSON format.

**Your wrapper needs to:**
- Capture git state: `git rev-parse HEAD`, `git status`, `git diff`
- Run claude CLI with JSON flags
- Parse JSON lines from stdout
- Enrich with environment detection (Python version, npm/pip/cargo present)
- Write structured logs to `~/.cc_sessions/`

**If JSON output doesn't work:** Fall back to parsing `~/.claude/debug/` logs

### Phase 3: Data Collection

**Goal: Collect 20-50 real sessions**

Use `cc-logger run` for actual work on OSS repos. Target diverse tasks:
- Bug fixes, features, debugging, refactoring, tests, performance

**Workflow:**
```bash
cd ~/some-oss-repo
cc-logger run "fix issue #123"
cc-logger show latest  # Verify logs captured correctly
```

**Validation checklist:**
- ✅ Conversation is readable
- ✅ Git diffs show actual changes
- ✅ Test outputs are captured
- ✅ Can reconstruct what happened

### Phase 4: Analysis & Next Steps

Analyze the collected sessions:
- **Categorize:** What task types? Languages? Success rate?
- **Quality filters:** What makes a session "task-worthy"?
- **Conversion feasibility:** Can we extract goals and verification?

**Deliverable:** Short report with statistics, example sessions, and recommendations for building the task generation pipeline.

---

## Usage (current `cc-logger` CLI)

This section describes how the tool works.

This repo installs a **`claude` shim** that wraps the real Claude Code CLI so logging happens automatically whenever you run `claude`.

Setup:

1) Point the shim at your real Claude Code binary (required):

```bash
export CC_LOGGER_REAL_CLAUDE="/path_to_claude_binary"
```

Note: you can find `/path_to_claude_binary` by typing `which claude` (before installing the shim).

2) Install the shim from this repo:

### Installation (from repo root)

From the repo root:

```bash
python3 -m pip install -e .
```

OR

```bash
brew install pipx
pipx ensurepath
pipx install -e .
```

3) Verify the shim is active:

```bash
which claude
which -a claude
```

`which claude` should point to the shim (for example `~/.local/bin/claude` when using pipx).

### Local paths

- **Raw Claude Code logs (input)**:
  - Default: `~/.claude/projects`
  - Override: set `CC_LOGGER_CLAUDE_PROJECTS_DIR`
- **Transformed logs output (written alongside raw logs)**:
  - Default: `~/.claude/projects/<project>/<session-id>/transformed-logs/`
  - Override root: set `CC_LOGGER_CLAUDE_PROJECTS_DIR`


### Commands

Run claude (as normal):

```bash
claude "your task"
```

List sessions:

```bash
cc-logger list
cc-logger list --bucket <s3-bucket>
```

Show all files related to a session id (local or S3):

```bash
cc-logger show <session-id>
cc-logger show <session-id> --bucket <s3-bucket>
```

Sync sessions to S3 (also auto-generates missing transformed logs):

```bash
cc-logger sync --all --bucket <s3-bucket>
cc-logger sync --all --bucket <s3-bucket> --dry-run
```

Notes:
- Sync is incremental: it lists existing keys per session in S3 and **uploads only missing objects**, skipping sessions that are already fully synced.
- `--dry-run` prints the `s3://...` object keys that would be uploaded, without making AWS calls or uploading anything.

Replay a transformed session from S3 (serves a local UI):

```bash
cc-logger replay --bucket <s3-bucket> <session-id>
cc-logger replay --bucket <s3-bucket> <session-id> --port <port>
```

### S3 layout

Uploads go under the `claude-code/` prefix:

```
s3://<bucket>/claude-code/<session-id>/<session-id>.jsonl
s3://<bucket>/claude-code/<session-id>/subagents/<agent-log>.jsonl
s3://<bucket>/claude-code/<session-id>/transformed-logs/session.jsonl
s3://<bucket>/claude-code/<session-id>/transformed-logs/metadata.json
s3://<bucket>/claude-code/<session-id>/transformed-logs/environment.json
s3://<bucket>/claude-code/<session-id>/transformed-logs/git_state.json
s3://<bucket>/claude-code/<session-id>/transformed-logs/subagents/<agentId>_session.jsonl
```

