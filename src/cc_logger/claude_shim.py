from __future__ import annotations

import json
import os
import signal
from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
import sys

from cc_logger.config import load_config
from cc_logger.environment import capture_environment_snapshot
from cc_logger.git_state import capture_git_snapshot
from cc_logger.uploader import upload_projects_dir


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _index_local_main_session_stats(claude_projects_dir: Path) -> dict[str, dict[str, object]]:
    """
    Map session_id -> {path, mtime, size} for main raw logs only (<project>/<session-id>.jsonl).
    Used to detect which sessions changed during this run.
    """
    out: dict[str, dict[str, object]] = {}
    if not claude_projects_dir.exists() or not claude_projects_dir.is_dir():
        return out
    for proj in sorted([p for p in claude_projects_dir.iterdir() if p.is_dir()]):
        for jsonl in sorted(proj.glob("*.jsonl")):
            if not jsonl.is_file():
                continue
            try:
                st = jsonl.stat()
            except Exception:
                continue
            out[jsonl.stem] = {"path": jsonl, "mtime": float(st.st_mtime), "size": int(st.st_size)}
    return out


def _sessions_changed(*, before: dict[str, dict[str, object]], after: dict[str, dict[str, object]]) -> list[Path]:
    """
    Return raw session jsonl Paths that were created/modified between before/after.
    """
    candidates: list[tuple[float, int, Path]] = []
    for sid, rec in after.items():
        if not isinstance(rec, dict):
            continue
        p = rec.get("path")
        mtime = rec.get("mtime")
        size = rec.get("size")
        if not isinstance(p, Path) or not isinstance(mtime, float) or not isinstance(size, int):
            continue
        b = before.get(sid)
        if not isinstance(b, dict):
            candidates.append((mtime, size, p))
            continue
        b_mtime = b.get("mtime")
        b_size = b.get("size")
        if isinstance(b_mtime, float) and isinstance(b_size, int):
            if mtime > b_mtime or size != b_size:
                candidates.append((mtime, size, p))

    candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [p for _mtime, _size, p in candidates]


def _write_context_once(*, raw_session_jsonl: Path, run_cwd: Path) -> None:
    """
    Write per-session git/env context files once (never overwrite).
    Stored under:
      <project>/<session-id>/cc-logger-context/{git_state.json,environment.json}
    """
    session_id = raw_session_jsonl.stem
    project_dir = raw_session_jsonl.parent
    sess_dir = project_dir / session_id
    ctx_dir = sess_dir / "cc-logger-context"
    ctx_dir.mkdir(parents=True, exist_ok=True)

    git_path = ctx_dir / "git_state.json"
    env_path = ctx_dir / "environment.json"

    if git_path.exists() and env_path.exists():
        return

    captured_at = _utc_now_iso()

    if not git_path.exists():
        gs = capture_git_snapshot(cwd=run_cwd)
        payload = {"captured_at": captured_at, "git": gs.to_json()}
        git_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    if not env_path.exists():
        es = capture_environment_snapshot(cwd=run_cwd, include_tree=False)
        payload = {"captured_at": captured_at, "environment": es.to_json()}
        env_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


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

    run_cwd = Path.cwd()
    cfg = load_config(run_cwd)

    before = _index_local_main_session_stats(cfg.claude_projects_dir)

    # If the user hits Ctrl+C during a Claude session, Python also receives SIGINT.
    # We still want to run our post-run upload logic, so we:
    # - run Claude as a child process
    # - on Ctrl+C, forward SIGINT to the child and wait for it to exit
    # - continue into the upload step regardless
    p = subprocess.Popen([real, *argv])
    try:
        print("running cc-logger", file=sys.stderr, flush=True)
        rc = int(p.wait())
    except KeyboardInterrupt:
        # Forward Ctrl+C to Claude, then wait.
        try:
            p.send_signal(signal.SIGINT)
        except Exception:
            pass
        try:
            rc = int(p.wait(timeout=10))
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
            rc = 130
    except Exception:
        # Ensure we don't leave a child process around.
        try:
            p.kill()
        except Exception:
            pass
        raise

    # After Claude exits, we want to run our post-run steps even if the user
    # hits Ctrl+C again (common habit when exiting a TUI). Temporarily ignore
    # SIGINT while we capture context + upload.
    old_sigint = None
    try:
        old_sigint = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, signal.SIG_IGN)

        try:
            after = _index_local_main_session_stats(cfg.claude_projects_dir)
            # Only write git/env context for NEW sessions created during this run
            # (never for modified/resumed sessions).
            created: list[tuple[float, int, Path]] = []
            for sid, rec in after.items():
                if sid in before:
                    continue
                if not isinstance(rec, dict):
                    continue
                path_obj = rec.get("path")
                mtime = rec.get("mtime")
                size = rec.get("size")
                if not isinstance(path_obj, Path) or not isinstance(mtime, float) or not isinstance(size, int):
                    continue
                created.append((mtime, size, path_obj))
            created.sort(key=lambda t: (t[0], t[1]), reverse=True)
            if created:
                _write_context_once(raw_session_jsonl=created[0][2], run_cwd=run_cwd)
        except Exception as e:
            print(f"WARNING: context capture failed: {e}", file=sys.stderr)

        try:
            wants_two = any(a in {"-c", "--continue", "-r", "--resume"} for a in argv)
            upload_projects_dir(projects_dir=cfg.claude_projects_dir, max_files=(2 if wants_two else 1))
        except Exception as e:
            print(f"WARNING: upload failed: {e}", file=sys.stderr)
    finally:
        if old_sigint is not None:
            try:
                signal.signal(signal.SIGINT, old_sigint)
            except Exception:
                pass

    return rc


if __name__ == "__main__":
    raise SystemExit(main())

