"""
Claude Code hook handlers for cc-logger.

These handlers are invoked by Claude Code via the hooks configuration in ~/.claude/settings.json.
They provide the primary integration mechanism that survives Claude Code updates.

Hooks:
  - SessionStart: Captures initial context
  - SessionEnd: Triggers final upload, captures context
  - Stop: Triggers intermediate upload during long sessions
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from cc_logger.config import load_config
from cc_logger.environment import capture_environment_snapshot
from cc_logger.git_state import capture_git_snapshot
from cc_logger.uploader import upload_projects_dir


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _get_session_info_from_env() -> dict[str, str | None]:
    """
    Extract session information from environment variables set by Claude Code hooks.

    Claude Code sets these environment variables when invoking hooks:
    - CLAUDE_SESSION_ID: The current session ID
    - CLAUDE_PROJECT_DIR: The project directory path
    - CLAUDE_WORKING_DIR: The working directory where Claude was invoked
    """
    return {
        "session_id": os.environ.get("CLAUDE_SESSION_ID"),
        "project_dir": os.environ.get("CLAUDE_PROJECT_DIR"),
        "working_dir": os.environ.get("CLAUDE_WORKING_DIR") or os.environ.get("PWD"),
    }


def _write_context_for_session(*, session_id: str, project_path: Path, working_dir: Path) -> None:
    """
    Write per-session git/env context files.
    Stored under: <project>/<session-id>/cc-logger-context/{git_state.json,environment.json}
    """
    ctx_dir = project_path / session_id / "cc-logger-context"
    ctx_dir.mkdir(parents=True, exist_ok=True)

    git_path = ctx_dir / "git_state.json"
    env_path = ctx_dir / "environment.json"

    captured_at = _utc_now_iso()

    if not git_path.exists():
        try:
            gs = capture_git_snapshot(cwd=working_dir)
            payload = {"captured_at": captured_at, "git": gs.to_json()}
            git_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except Exception as e:
            print(f"WARNING: git capture failed: {e}", file=sys.stderr)

    if not env_path.exists():
        try:
            es = capture_environment_snapshot(cwd=working_dir, include_tree=False)
            payload = {"captured_at": captured_at, "environment": es.to_json()}
            env_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except Exception as e:
            print(f"WARNING: env capture failed: {e}", file=sys.stderr)


def _ensure_daemon_running() -> bool:
    """
    Start the daemon if it's not already running.
    Returns True if daemon is running (either started or was already running).
    """
    from cc_logger.daemon import is_daemon_running, start_daemon

    if is_daemon_running():
        return True

    try:
        start_daemon()
        return True
    except Exception as e:
        print(f"WARNING: failed to start daemon: {e}", file=sys.stderr)
        return False


def on_session_start() -> int:
    """
    Handler for SessionStart hook.

    - Ensures the file watcher daemon is running
    - Captures initial git/env context for the session
    """
    session_info = _get_session_info_from_env()
    session_id = session_info.get("session_id")
    working_dir = session_info.get("working_dir")

    # Start daemon for real-time uploads
    _ensure_daemon_running()

    # Capture context if we have session info
    if session_id and working_dir:
        cfg = load_config(Path(working_dir))
        project_dir = session_info.get("project_dir")

        if project_dir:
            project_path = Path(project_dir)
        else:
            # Fall back to finding it in the projects directory
            project_path = cfg.claude_projects_dir
            # Try to find the correct project subdirectory
            for proj in cfg.claude_projects_dir.iterdir():
                if proj.is_dir() and (proj / f"{session_id}.jsonl").exists():
                    project_path = proj
                    break

        _write_context_for_session(
            session_id=session_id,
            project_path=project_path,
            working_dir=Path(working_dir),
        )

    return 0


def on_session_end() -> int:
    """
    Handler for SessionEnd hook.

    - Triggers final upload of session data
    - Captures final context if not already captured
    """
    session_info = _get_session_info_from_env()
    session_id = session_info.get("session_id")
    working_dir = session_info.get("working_dir")

    # Capture context if we have session info
    if session_id and working_dir:
        cfg = load_config(Path(working_dir))
        project_dir = session_info.get("project_dir")

        if project_dir:
            project_path = Path(project_dir)
        else:
            project_path = cfg.claude_projects_dir
            for proj in cfg.claude_projects_dir.iterdir():
                if proj.is_dir() and (proj / f"{session_id}.jsonl").exists():
                    project_path = proj
                    break

        _write_context_for_session(
            session_id=session_id,
            project_path=project_path,
            working_dir=Path(working_dir),
        )

    # Trigger upload
    try:
        cfg = load_config(Path.cwd())
        upload_projects_dir(projects_dir=cfg.claude_projects_dir, max_files=1)
    except Exception as e:
        print(f"WARNING: upload failed: {e}", file=sys.stderr)

    return 0


def on_intermediate_upload() -> int:
    """
    Handler for Stop hook (intermediate uploads).

    Triggered during long sessions to upload progress without waiting for session end.
    """
    try:
        cfg = load_config(Path.cwd())
        upload_projects_dir(projects_dir=cfg.claude_projects_dir, max_files=1)
    except Exception as e:
        print(f"WARNING: intermediate upload failed: {e}", file=sys.stderr)

    return 0


def main() -> int:
    """
    CLI entry point for cc-logger-hook command.

    Usage:
        cc-logger-hook session-start
        cc-logger-hook session-end
        cc-logger-hook intermediate-upload
    """
    argv = sys.argv[1:]

    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage: cc-logger-hook <command>\n\n"
            "commands:\n"
            "  session-start       Handle SessionStart hook\n"
            "  session-end         Handle SessionEnd hook\n"
            "  intermediate-upload Handle Stop hook for intermediate uploads\n"
        )
        return 0

    cmd = argv[0]

    if cmd == "session-start":
        return on_session_start()
    elif cmd == "session-end":
        return on_session_end()
    elif cmd == "intermediate-upload":
        return on_intermediate_upload()
    else:
        print(f"ERROR: unknown command: {cmd}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
