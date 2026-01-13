from __future__ import annotations

from dataclasses import dataclass, asdict
import os
from pathlib import Path
import platform
import re
import subprocess
import shutil
from typing import Any, Optional

from cc_logger.git_state import _run_git  # re-use internal helper


def _run_cmd(cmd: list[str], *, cwd: Path) -> Optional[str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            check=False,
            capture_output=True,
            text=True,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or proc.stderr or "").strip()
    return out if out else None


def _is_text_file(path: Path, *, max_probe_bytes: int = 4096) -> bool:
    try:
        data = path.read_bytes()[:max_probe_bytes]
    except Exception:
        return False
    if b"\x00" in data:
        return False
    return True


def _read_text_limited(path: Path, *, max_chars: int) -> Optional[str]:
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    if len(txt) > max_chars:
        return txt[:max_chars] + "\n...<truncated>...\n"
    return txt


def _sanitized_env_vars() -> dict[str, str]:
    """
    Keep most env var values, but redact keys that look secret-y.
    """
    secret_key_re = re.compile(
        r"("
        r"SECRET|TOKEN|API[_-]?KEY|ACCESS[_-]?KEY|PRIVATE[_-]?KEY|PASSWORD|PASS|PWD|"
        r"AUTH|BEARER|COOKIE|SESSION|JWT|"
        r"AWS|GCP|GOOGLE|AZURE|"
        r"OPENAI|ANTHROPIC|CLAUDE|"
        r")",
        re.IGNORECASE,
    )
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        if secret_key_re.search(k):
            out[k] = "<redacted>"
            continue
        out[k] = v.replace("\n", "\\n")
    return out


def _detect_repo_root(cwd: Path) -> Optional[Path]:
    top = _run_git(["rev-parse", "--show-toplevel"], cwd=cwd)
    if not top:
        return None
    try:
        return Path(top).resolve()
    except Exception:
        return None


def _project_tree(repo_root: Path, *, max_entries: int = 5000) -> dict[str, Any]:
    """
    Return a pruned file tree listing as relative POSIX paths.
    Excludes common huge/irrelevant directories.
    """
    exclude_dirs = {
        ".git",
        "node_modules",
        ".next",
        "dist",
        "build",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
    }

    files_out: list[str] = []
    truncated = False

    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        rel_root = Path(root).resolve().relative_to(repo_root)
        for fn in files:
            rel = (rel_root / fn).as_posix()
            files_out.append(rel)
            if len(files_out) >= max_entries:
                truncated = True
                return {
                    "root": str(repo_root),
                    "files": files_out,
                    "truncated": truncated,
                    "max_entries": max_entries,
                }

    return {"root": str(repo_root), "files": files_out, "truncated": truncated, "max_entries": max_entries}


def _key_files(repo_root: Path) -> dict[str, bool]:
    names = [
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "requirements.txt",
        "pyproject.toml",
        "Pipfile",
        "Cargo.toml",
        "go.mod",
        "Gemfile",
        "pom.xml",
        "build.gradle",
        "Makefile",
    ]
    return {n: (repo_root / n).exists() for n in names}


def _detect_runtimes_and_tools(cwd: Path) -> dict[str, Any]:
    """
    Returns versions for common runtimes and presence of package managers.
    """
    def which(name: str) -> Optional[str]:
        p = shutil.which(name)
        return p if p else None

    versions: dict[str, Optional[str]] = {
        "python": _run_cmd(["python3", "--version"], cwd=cwd),
        "node": _run_cmd(["node", "--version"], cwd=cwd),
        "go": _run_cmd(["go", "version"], cwd=cwd),
        "rustc": _run_cmd(["rustc", "--version"], cwd=cwd),
        "cargo": _run_cmd(["cargo", "--version"], cwd=cwd),
        "ruby": _run_cmd(["ruby", "--version"], cwd=cwd),
        "java": _run_cmd(["java", "-version"], cwd=cwd),
        "javac": _run_cmd(["javac", "-version"], cwd=cwd),
    }

    tools: dict[str, Optional[str]] = {
        "pip": which("pip"),
        "pip3": which("pip3"),
        "npm": which("npm"),
        "pnpm": which("pnpm"),
        "yarn": which("yarn"),
        "bun": which("bun"),
        "poetry": which("poetry"),
        "uv": which("uv"),
        "conda": which("conda"),
        "make": which("make"),
        "cmake": which("cmake"),
        "gradle": which("gradle"),
        "mvn": which("mvn"),
    }

    return {"versions": versions, "package_managers": tools}


@dataclass
class EnvironmentSnapshot:
    working_directory: str
    repo_root: Optional[str]
    os: dict[str, Any]
    runtimes: dict[str, Any]
    env_vars: dict[str, str]
    key_files: Optional[dict[str, bool]] = None
    project_tree: Optional[dict[str, Any]] = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def capture_environment_snapshot(*, cwd: Path, include_tree: bool = True) -> EnvironmentSnapshot:
    repo = _detect_repo_root(cwd)
    repo_str = str(repo) if repo else None

    os_info = {
        "platform": platform.system(),
        "platform_release": platform.release(),
        "platform_version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
    }

    runtimes = _detect_runtimes_and_tools(cwd)
    env_vars = _sanitized_env_vars()

    key_files = _key_files(repo) if repo else None
    tree = _project_tree(repo) if (repo and include_tree) else None

    return EnvironmentSnapshot(
        working_directory=str(cwd),
        repo_root=repo_str,
        os=os_info,
        runtimes=runtimes,
        env_vars=env_vars,
        key_files=key_files,
        project_tree=tree,
    )


def _git_show_file(*, cwd: Path, spec: str) -> Optional[str]:
    """
    `spec` can be:
    - "HEAD:path"
    - ":path" (index)
    - "<sha>:path"
    """
    return _run_git(["show", spec], cwd=cwd)


def _git_diff_full(*, cwd: Path) -> dict[str, str]:
    """
    Full working-tree snapshot (disregard commits).
    - staged diff
    - unstaged diff
    - porcelain status including untracked + ignored
    """
    status = _run_git(["status", "--porcelain=v1", "-b", "--ignored"], cwd=cwd) or ""
    diff_unstaged = _run_git(["diff", "--no-color"], cwd=cwd) or ""
    diff_staged = _run_git(["diff", "--no-color", "--cached"], cwd=cwd) or ""
    return {
        "git_status_porcelain": status,
        "git_diff_unstaged": diff_unstaged,
        "git_diff_staged": diff_staged,
    }


def _parse_porcelain_paths(status_porcelain: str) -> dict[str, list[str]]:
    """
    Parse `git status --porcelain=v1 -b --ignored`.
    Returns staged/unstaged/untracked/ignored path lists (relative paths).
    """
    staged: list[str] = []
    unstaged: list[str] = []
    untracked: list[str] = []
    ignored: list[str] = []

    for ln in status_porcelain.splitlines():
        ln = ln.rstrip("\n")
        if not ln or ln.startswith("##"):
            continue
        if ln.startswith("?? "):
            untracked.append(ln[3:])
            continue
        if ln.startswith("!! "):
            ignored.append(ln[3:])
            continue
        if len(ln) < 4:
            continue
        x = ln[0]
        y = ln[1]
        path = ln[3:]
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if x != " ":
            staged.append(path)
        if y != " ":
            unstaged.append(path)

    def _uniq(xs: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in xs:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    return {
        "staged": _uniq(staged),
        "unstaged": _uniq(unstaged),
        "untracked": _uniq(untracked),
        "ignored": _uniq(ignored),
    }

def build_environment_state(
    *,
    env_start: EnvironmentSnapshot,
    env_end: EnvironmentSnapshot,
    cwd: Path,
    max_file_chars: int = 200_000,
) -> dict[str, Any]:
    """
    Build `environment.json` per README.
    Includes:
    - working directory start/end
    - project tree (pruned)
    - runtime + key files + sanitized env vars
    - before/after/diff for net-changed tracked files relative to the session start commit
    """
    out: dict[str, Any] = {
        "working_directory_start": env_start.working_directory,
        "working_directory_end": env_end.working_directory,
        "repo_root": env_start.repo_root or env_end.repo_root,
        "os": env_end.os,
        "runtimes": env_end.runtimes,
        "env_vars": env_end.env_vars,
        "key_files": env_end.key_files,
        "project_tree": env_end.project_tree,
        # Full diffs/status independent of commits.
        "diff": None,
        "files_changed": [],
        "files_changed_truncated": False,
    }

    repo_root = out.get("repo_root")
    if not repo_root:
        return out
    repo_root_path = Path(repo_root)

    # Full working tree diff snapshot + parsed paths.
    diff_blob = _git_diff_full(cwd=repo_root_path)
    out["diff"] = diff_blob
    paths = _parse_porcelain_paths(diff_blob.get("git_status_porcelain", "") or "")

    # "Include everything" for diffs: staged + unstaged are in `out["diff"]`.
    # For files_changed, include staged/unstaged/untracked (ignored is recorded in porcelain
    # but omitted from files_changed to avoid massive noise like node_modules/.next).
    changed_paths = paths["staged"] + paths["unstaged"] + paths["untracked"]

    # De-dupe preserve order
    seen: set[str] = set()
    ordered: list[str] = []
    for p in changed_paths:
        if p not in seen:
            seen.add(p)
            ordered.append(p)

    file_entries: list[dict[str, Any]] = []

    def _too_big(s: Optional[str]) -> bool:
        return s is not None and len(s) > max_file_chars

    for relpath in ordered:
        relpath = relpath.strip()
        if not relpath:
            continue
        # Git porcelain includes untracked directories as "?? dir/". These are noise for
        # "Full file contents" requirements; only include files.
        if relpath.endswith("/"):
            continue

        status = "modified"
        if relpath in paths["untracked"]:
            status = "created"

        before_text: Optional[str] = None
        after_text: Optional[str] = None

        # before: HEAD version if tracked
        if status != "created":
            before_text = _git_show_file(cwd=repo_root_path, spec=f"HEAD:{relpath}")

        # after: staged => index, else working tree
        if relpath in paths["staged"]:
            after_text = _git_show_file(cwd=repo_root_path, spec=f":{relpath}")
        else:
            p = repo_root_path / relpath
            if p.exists() and p.is_file() and _is_text_file(p):
                after_text = _read_text_limited(p, max_chars=max_file_chars)
            elif not p.exists() and status != "created":
                status = "deleted"
                after_text = None

        patch_unstaged = _run_git(["diff", "--no-color", "--", relpath], cwd=repo_root_path) or ""
        patch_staged = _run_git(["diff", "--no-color", "--cached", "--", relpath], cwd=repo_root_path) or ""

        entry: dict[str, Any] = {
            "path": relpath,
            "status": status,
            "before": None if _too_big(before_text) else before_text,
            "after": None if _too_big(after_text) else after_text,
            "diff": {"unstaged": patch_unstaged, "staged": patch_staged},
            "before_truncated": _too_big(before_text),
            "after_truncated": _too_big(after_text),
        }
        file_entries.append(entry)

        if len(file_entries) >= 2000:
            out["files_changed_truncated"] = True
            break

    out["files_changed"] = file_entries
    return out


def write_environment(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        __import__("json").dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

