from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Any, Iterable, Optional
from cc_logger.environment import EnvironmentSnapshot, build_environment_state, write_environment
from cc_logger.git_state import GitSnapshot, build_git_state, write_git_state
from cc_logger.metadata import derive_metadata_from_events, write_metadata
from cc_logger.session_writer import write_session_jsonl


def _iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def _write_transformed_subagent_sessions(*, project_dir: Path, session_id: str) -> None:
    """
    If Claude created subagent logs for this session, transform each raw
    `subagents/agent-*.jsonl` into a compact `session.jsonl` view and write to:

      <project>/<session-id>/transformed-logs/subagents/<agentId>_session.jsonl
    """
    raw_subagents_dir = project_dir / session_id / "subagents"
    if not raw_subagents_dir.exists() or not raw_subagents_dir.is_dir():
        return

    out_dir = (project_dir / session_id / "transformed-logs") / "subagents"
    out_dir.mkdir(parents=True, exist_ok=True)

    for raw_path in sorted(raw_subagents_dir.glob("*.jsonl")):
        if not raw_path.is_file():
            continue
        agent_id = raw_path.stem  # e.g. "agent-a1de2cb"
        dst = out_dir / f"{agent_id}_session.jsonl"
        events = list(_iter_jsonl(raw_path))
        write_session_jsonl(claude_events=events, dst=dst)


def ingest_session(
    *,
    session_id: str,
    project_dir: Path,
    claude_jsonl_path: Path,
    git_start: Optional[GitSnapshot] = None,
    git_end: Optional[GitSnapshot] = None,
    env_start: Optional[EnvironmentSnapshot] = None,
    env_end: Optional[EnvironmentSnapshot] = None,
    run_cwd: Optional[Path] = None,
    workspace_snapshot_path: Optional[Path] = None,
) -> None:
    """
    Transform a raw Claude session jsonl into cc-logger transformed outputs under:
      <project>/<session-id>/transformed-logs/
    """
    out_dir = project_dir / session_id / "transformed-logs"
    out_dir.mkdir(parents=True, exist_ok=True)

    session_out = out_dir / "session.jsonl"
    metadata_out = out_dir / "metadata.json"
    git_state_out = out_dir / "git_state.json"
    env_out = out_dir / "environment.json"

    events = list(_iter_jsonl(claude_jsonl_path))
    write_session_jsonl(claude_events=events, dst=session_out)
    md = derive_metadata_from_events(session_id, claude_jsonl_path, events)
    write_metadata(metadata_out, md)

    # Transform subagent logs (session.jsonl only; no per-agent metadata).
    _write_transformed_subagent_sessions(project_dir=project_dir, session_id=session_id)

    if workspace_snapshot_path is not None and workspace_snapshot_path.exists():
        try:
            shutil.move(str(workspace_snapshot_path), str(out_dir / "workspace.tar.gz"))
        except Exception:
            pass

    if git_start is not None and git_end is not None and run_cwd is not None:
        payload = build_git_state(snapshot_start=git_start, snapshot_end=git_end, run_cwd=run_cwd)
        write_git_state(git_state_out, payload)

    if env_start is not None and env_end is not None and run_cwd is not None:
        env_payload = build_environment_state(
            env_start=env_start,
            env_end=env_end,
            cwd=run_cwd,
        )
        write_environment(env_out, env_payload)

    # NOTE: verification.json generation is disabled for now.

