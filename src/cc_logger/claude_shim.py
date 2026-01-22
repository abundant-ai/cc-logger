from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

from cc_logger.config import load_config
from cc_logger.environment import capture_environment_snapshot
from cc_logger.git_state import capture_git_snapshot
from cc_logger.ingest import ingest_session
from cc_logger.uploader import upload_projects_dir
from cc_logger.workspace_snapshot import create_temp_workspace_snapshot_tar_gz


def _index_local_main_session_jsonls(claude_projects_dir: Path) -> dict[str, Path]:
    """
    Map session_id -> <project>/<session-id>.jsonl (main raw logs only).
    """
    out: dict[str, Path] = {}
    if not claude_projects_dir.exists() or not claude_projects_dir.is_dir():
        return out
    for proj in sorted([p for p in claude_projects_dir.iterdir() if p.is_dir()]):
        for jsonl in sorted(proj.glob("*.jsonl")):
            if not jsonl.is_file():
                continue
            out[jsonl.stem] = jsonl
    return out


def _parse_session_id(args: list[str]) -> str | None:
    for i, a in enumerate(args):
        if a == "--session-id" and i + 1 < len(args):
            v = args[i + 1]
            return v if v and not v.startswith("-") else None
        if a.startswith("--session-id="):
            v = a.split("=", 1)[1]
            return v if v else None
    return None


def _ensure_session_id(args: list[str]) -> tuple[list[str], str]:
    existing = _parse_session_id(args)
    if existing:
        return args, existing
    session_id = str(uuid.uuid4())
    return ["--session-id", session_id, *args], session_id


def _is_passthrough_subcommand(argv: list[str]) -> bool:
    """
    Non-session subcommands.
    """
    if not argv:
        return False
    return argv[0] in {"update", "mcp"}


def _is_passthrough_flag_only(argv: list[str]) -> bool:
    """
    Flags that should not start/ingest a session.
    """
    return any(a in {"-v", "--version"} for a in argv)


def _is_passthrough(argv: list[str]) -> bool:
    """
    Forward to real `claude` unchanged (no injection/ingest).
    """
    return _is_passthrough_subcommand(argv) or _is_passthrough_flag_only(argv)


def _find_real_claude() -> str | None:
    """
    Resolve real `claude`.
    - If CC_LOGGER_REAL_CLAUDE is set, use it.
    - Else, use "which" behavior by skipping this shim's directory in PATH.
    """
    env = os.environ.get("CC_LOGGER_REAL_CLAUDE")
    if isinstance(env, str) and env.strip():
        p = Path(env.strip()).expanduser()
        if p.exists() and os.access(str(p), os.X_OK):
            return str(p)

    shim_dir_raw = Path(sys.argv[0]).expanduser().parent
    try:
        shim_dir_resolved = Path(sys.argv[0]).expanduser().resolve().parent
    except Exception:
        shim_dir_resolved = None

    path_parts = [p for p in (os.environ.get("PATH") or "").split(os.pathsep) if p]
    # Exclude the shim directory as it appears on PATH (often ~/.local/bin) and
    # the resolved target directory (often the pipx venv bin/).
    filtered: list[str] = []
    for p in path_parts:
        try:
            rp = Path(p).expanduser().resolve()
        except Exception:
            rp = None
        if Path(p).expanduser() == shim_dir_raw:
            continue
        if rp is not None and shim_dir_resolved is not None and rp == shim_dir_resolved:
            continue
        filtered.append(p)
    filtered_path = os.pathsep.join(filtered)

    real = shutil.which("claude", path=filtered_path)
    if not (isinstance(real, str) and real.strip()):
        return None
    # Last-resort guard: never return ourselves.
    try:
        if Path(real).expanduser().resolve() == Path(sys.argv[0]).expanduser().resolve():
            return None
    except Exception:
        pass
    return real


def main() -> int:
    argv = sys.argv[1:]

    real = _find_real_claude()
    if not real:
        print(
            "ERROR: could not find the real `claude` binary.\n"
            "- Set CC_LOGGER_REAL_CLAUDE=/absolute/path/to/real/claude (optional, but helps disambiguate)\n"
            "- Or ensure exactly one non-shim `claude` exists on your PATH",
            file=sys.stderr,
        )
        return 2

    if _is_passthrough(argv):
        proc = subprocess.run([real, *argv], check=False)
        return int(proc.returncode)

    is_continue_resume = any(a in {"-c", "--continue", "-r", "--resume"} for a in argv)

    run_cwd = Path.cwd()
    cfg = load_config(run_cwd)

    forwarded = argv
    session_id: str | None = None
    if not is_continue_resume:
        forwarded, session_id = _ensure_session_id(argv)

    env_start = capture_environment_snapshot(cwd=run_cwd, include_tree=True)
    git_start = capture_git_snapshot(cwd=run_cwd)
    snapshot_tmp: Path | None = None
    try:
        snapshot_tmp = create_temp_workspace_snapshot_tar_gz(src_dir=run_cwd)
    except Exception as e:
        print(f"WARNING: workspace snapshot failed: {e}", file=sys.stderr)

    proc = subprocess.run([real, *forwarded], check=False)
    git_end = capture_git_snapshot(cwd=run_cwd)
    env_end = capture_environment_snapshot(cwd=run_cwd, include_tree=True)

    try:
        after_index = _index_local_main_session_jsonls(cfg.claude_projects_dir)
        claude_jsonl = after_index.get(session_id or "")
        if session_id and claude_jsonl and claude_jsonl.exists():
            ingest_session(
                session_id=claude_jsonl.stem,
                project_dir=claude_jsonl.parent,
                claude_jsonl_path=claude_jsonl,
                git_start=git_start,
                git_end=git_end,
                env_start=env_start,
                env_end=env_end,
                run_cwd=run_cwd,
                workspace_snapshot_path=snapshot_tmp,
            )
        else:
            if session_id:
                print(
                    "WARNING: could not find Claude session jsonl to ingest.\n"
                    f"- session_id: {session_id}\n"
                    f"- searched under: {cfg.claude_projects_dir}\n",
                    file=sys.stderr,
                )
        # Always sync the full projects dir so --continue/--resume stays correct.
        try:
            upload_projects_dir(projects_dir=cfg.claude_projects_dir)
        except Exception as e:
            print(f"WARNING: upload failed: {e}", file=sys.stderr)
    except Exception as e:
        print(f"WARNING: ingest failed: {e}", file=sys.stderr)
    finally:
        if snapshot_tmp and snapshot_tmp.exists():
            try:
                snapshot_tmp.unlink()
            except Exception:
                pass

    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())

