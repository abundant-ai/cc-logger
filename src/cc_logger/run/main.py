from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import uuid

from cc_logger.config import load_config
from cc_logger.environment import capture_environment_snapshot
from cc_logger.git_state import capture_git_snapshot
from cc_logger.ingest import ingest_session


def _find_claude_session_jsonl(claude_projects_dir: Path, session_id: str) -> Path | None:
    target_name = f"{session_id}.jsonl"
    if not claude_projects_dir.exists():
        return None
    return next(claude_projects_dir.rglob(target_name), None)


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(Path.cwd())
    task = args.task
    session_id = str(uuid.uuid4())

    try:
        env_start = capture_environment_snapshot(cwd=Path.cwd(), include_tree=True)
        git_start = capture_git_snapshot(cwd=Path.cwd())
        proc = subprocess.run(["claude", "--session-id", session_id, task], check=False)
        git_end = capture_git_snapshot(cwd=Path.cwd())
        env_end = capture_environment_snapshot(cwd=Path.cwd(), include_tree=True)
    except FileNotFoundError:
        print("ERROR: claude command not found: claude", file=sys.stderr)
        return 2

    claude_jsonl = _find_claude_session_jsonl(cfg.claude_projects_dir, session_id)

    if not claude_jsonl or not claude_jsonl.exists():
        msg = (
            "ERROR: Could not find Claude session jsonl.\n"
            f"- session_id: {session_id}\n"
            f"- searched under: {cfg.claude_projects_dir}\n"
        )
        print(msg, file=sys.stderr)
        return 3

    ingest_session(
        session_id=session_id,
        project_dir=claude_jsonl.parent,
        claude_jsonl_path=claude_jsonl,
        git_start=git_start,
        git_end=git_end,
        env_start=env_start,
        env_end=env_end,
        run_cwd=Path.cwd(),
    )
    return int(proc.returncode)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="cc-logger run",
        add_help=True,
        description='Run Claude then ingest (uses a uuid4 session id): cc-logger run "task"',
    )
    p.add_argument("task")
    args = p.parse_args(argv)
    return int(_cmd_run(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

