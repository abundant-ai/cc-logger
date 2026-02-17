"""
Claude Code hook handlers for cc-logger.

These handlers are invoked by Claude Code via the hooks configuration in ~/.claude/settings.json.
They provide the primary integration mechanism that survives Claude Code updates.

Hooks:
  - SessionStart: Print a small startup message
  - SessionEnd: Final upload on session termination
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from cc_logger.config import load_config
from cc_logger.uploader import upload_transcript_path


def _read_hook_stdin_json() -> dict[str, Any]:
    """
    Claude Code command hooks receive JSON on stdin.
    We mainly use `transcript_path` (the exact raw session .jsonl file path).
    """
    # If run manually, stdin may be a TTY and read() would block.
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
    except Exception:
        return {}

    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    if not isinstance(raw, str):
        return {}
    raw = raw.strip()
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def _get_transcript_path_from_input(inp: dict[str, Any]) -> Path | None:
    tp = inp.get("transcript_path")
    if isinstance(tp, str) and tp.strip():
        try:
            return Path(tp.strip()).expanduser().resolve()
        except Exception:
            return None
    return None


def on_stream_flush() -> int:
    """
    Upload the current transcript on every hook invocation.
    """
    try:
        inp = _read_hook_stdin_json()
        cfg = load_config(Path.cwd())
        tp = _get_transcript_path_from_input(inp)
        if tp is None:
            print("WARNING: missing transcript_path on hook stdin; skipping stream flush", file=sys.stderr)
            return 0

        upload_transcript_path(transcript_path=tp, projects_dir=cfg.claude_projects_dir)
    except Exception as e:
        print(f"WARNING: stream flush failed: {e}", file=sys.stderr)
    return 0


def on_session_start() -> int:
    """
    Minimal SessionStart hook: prints a small message.
    """
    # Consume stdin JSON if present (avoid leaving unread data).
    _read_hook_stdin_json()
    # NOTE: SessionStart stdout is typically injected into Claude's context, not shown to the user.
    # Use `systemMessage` so it visibly appears in the UI/terminal.
    print(
        json.dumps(
            {
                "systemMessage": "running cc-logger",
                "suppressOutput": True,
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": "running cc-logger",
                },
            }
        )
    )
    return 0


def main() -> int:
    """
    CLI entry point for cc-logger-hook command.

    Usage:
        cc-logger-hook session-start
        cc-logger-hook stream-flush
    """
    argv = sys.argv[1:]

    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage: cc-logger-hook <command>\n\n"
            "commands:\n"
            "  session-start       Print a startup message\n"
            "  stream-flush        Upload current transcript to S3\n"
        )
        return 0

    cmd = argv[0]

    if cmd == "session-start":
        return on_session_start()
    elif cmd == "stream-flush":
        return on_stream_flush()
    else:
        print(f"ERROR: unknown command: {cmd}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
