from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import re
import subprocess
from pathlib import Path
from typing import Any, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _run_git(args: list[str], *, cwd: Path) -> Optional[str]:
    """
    Run a git command and return stdout (stripped) on success, else None.
    Never raises for common git failures (not a repo, no remote, etc).
    """
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            check=False,
            capture_output=True,
            text=True,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").rstrip("\n")


@dataclass
class GitStatus:
    porcelain: str
    branch_headline: Optional[str] = None
    ahead: Optional[int] = None
    behind: Optional[int] = None
    staged: list[str] = None  # type: ignore[assignment]
    unstaged: list[str] = None  # type: ignore[assignment]
    untracked: list[str] = None  # type: ignore[assignment]

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("staged", "unstaged", "untracked"):
            if d.get(k) is None:
                d[k] = []
        return d


@dataclass
class GitSnapshot:
    repo_path: Optional[str]
    branch: Optional[str]
    commit_sha: Optional[str]
    status: Optional[GitStatus]
    remote_url: Optional[str]

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        if self.status is not None:
            d["status"] = self.status.to_json()
        return d


def _parse_porcelain_status(porcelain: str) -> GitStatus:
    """
    Parse `git status --porcelain=v1 -b` into staged/unstaged/untracked file lists.
    """
    staged: list[str] = []
    unstaged: list[str] = []
    untracked: list[str] = []

    lines = [ln.rstrip("\n") for ln in porcelain.splitlines() if ln.strip()]
    branch_headline = lines[0] if lines and lines[0].startswith("##") else None

    ahead = None
    behind = None
    if branch_headline:
        m = re.search(r"\[([^\]]+)\]", branch_headline)
        if m:
            bracket = m.group(1)
            m2 = re.search(r"ahead\s+(\d+)", bracket)
            if m2:
                ahead = int(m2.group(1))
            m3 = re.search(r"behind\s+(\d+)", bracket)
            if m3:
                behind = int(m3.group(1))

    for ln in lines[1:] if branch_headline else lines:
        if ln.startswith("?? "):
            untracked.append(ln[3:])
            continue
        if len(ln) < 4:
            continue
        x = ln[0]
        y = ln[1]
        path = ln[3:]
        # Handle rename format: "R  old -> new"
        if " -> " in path:
            parts = path.split(" -> ", 1)
            path = parts[1]
        if x != " ":
            staged.append(path)
        if y != " ":
            unstaged.append(path)

    # De-dupe but preserve order.
    def _uniq(xs: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in xs:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    return GitStatus(
        porcelain=porcelain,
        branch_headline=branch_headline,
        ahead=ahead,
        behind=behind,
        staged=_uniq(staged),
        unstaged=_uniq(unstaged),
        untracked=_uniq(untracked),
    )


def _get_remote_url(*, cwd: Path) -> Optional[str]:
    # Prefer origin, fall back to first remote.
    origin = _run_git(["remote", "get-url", "origin"], cwd=cwd)
    if origin:
        return origin.strip()
    remotes = _run_git(["remote"], cwd=cwd)
    if not remotes:
        return None
    first = remotes.splitlines()[0].strip()
    if not first:
        return None
    url = _run_git(["remote", "get-url", first], cwd=cwd)
    return url.strip() if url else None


def capture_git_snapshot(*, cwd: Path) -> GitSnapshot:
    """
    Capture git state for the repo containing `cwd` (or return empty fields if not a git repo).
    """
    is_inside = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=cwd)
    if is_inside != "true":
        return GitSnapshot(
            repo_path=None,
            branch=None,
            commit_sha=None,
            status=None,
            remote_url=None,
        )

    repo_root = _run_git(["rev-parse", "--show-toplevel"], cwd=cwd)
    repo_path = repo_root.strip() if repo_root else str(cwd)

    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd)
    if branch:
        branch = branch.strip()

    sha = _run_git(["rev-parse", "HEAD"], cwd=cwd)
    if sha:
        sha = sha.strip()

    porcelain = _run_git(["status", "--porcelain=v1", "-b"], cwd=cwd) or ""
    status = _parse_porcelain_status(porcelain)

    remote_url = _get_remote_url(cwd=cwd)

    return GitSnapshot(
        repo_path=repo_path,
        branch=branch,
        commit_sha=sha,
        status=status,
        remote_url=remote_url,
    )


def _diff_text_between_commits(*, cwd: Path, a: str, b: str) -> Optional[str]:
    return _run_git(["diff", "--no-color", a, b], cwd=cwd)


def _name_status_between_commits(*, cwd: Path, a: str, b: str) -> Optional[str]:
    # NOTE: `git diff --name-status a b` is a *net* diff. For sessions that create
    # then delete the same file (net-zero), this returns empty even though the file
    # was touched. For the README "List of files modified/created/deleted", it's
    # more useful to look at the commit range and aggregate file actions.
    #
    # `a..b` means: commits reachable from b excluding a (i.e., changes made after a).
    return _run_git(["log", "--name-status", "--pretty=format:", f"{a}..{b}"], cwd=cwd)


def _parse_name_status(text: str) -> dict[str, list[str]]:
    modified: list[str] = []
    added: list[str] = []
    deleted: list[str] = []

    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split("\t")
        code = parts[0].strip()
        if not code:
            continue
        # Only handle lines that look like name-status records.
        # Commit messages are filtered out by --pretty=format: but be defensive anyway.
        if not (code[0].isalpha() or code.startswith("R")):
            continue
        if code.startswith("R") and len(parts) >= 3:
            # treat rename as "modified" for our simple summary, keep new path
            modified.append(parts[2])
            continue
        if len(parts) < 2:
            continue
        path = parts[1]
        if code == "M":
            modified.append(path)
        elif code == "A":
            added.append(path)
        elif code == "D":
            deleted.append(path)
        else:
            # Other codes (C, T, U, etc) treated as modified
            modified.append(path)

    # De-dupe preserve order
    def _uniq(xs: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for x in xs:
            if x not in seen:
                seen.add(x)
                out.append(x)
        return out

    return {"modified": _uniq(modified), "created": _uniq(added), "deleted": _uniq(deleted)}


def build_git_state(
    *,
    snapshot_start: GitSnapshot,
    snapshot_end: GitSnapshot,
    run_cwd: Path,
) -> dict[str, Any]:
    """
    Build the `git_state.json` payload per README.
    """
    repo_path = snapshot_start.repo_path or snapshot_end.repo_path
    is_git_repo = bool(repo_path)

    out: dict[str, Any] = {
        "is_git_repo": is_git_repo,
        "repo_path": repo_path,
        "remote_url": snapshot_start.remote_url or snapshot_end.remote_url,
        "branch": snapshot_start.branch or snapshot_end.branch,
        "initial_commit_sha": snapshot_start.commit_sha,
        "final_commit_sha": snapshot_end.commit_sha,
        "git_status_start": snapshot_start.status.to_json() if snapshot_start.status else None,
        "git_status_end": snapshot_end.status.to_json() if snapshot_end.status else None,
        "full_diff": None,
        "files": {"modified": [], "created": [], "deleted": []},
    }

    if is_git_repo and snapshot_start.commit_sha and snapshot_end.commit_sha:
        a = snapshot_start.commit_sha
        b = snapshot_end.commit_sha
        diff = _diff_text_between_commits(cwd=run_cwd, a=a, b=b)
        out["full_diff"] = {
            "command": f"git diff {a} {b}",
            "from": a,
            "to": b,
            "text": diff if diff is not None else "",
        }
        ns = _name_status_between_commits(cwd=run_cwd, a=a, b=b)
        if ns:
            out["files"] = _parse_name_status(ns)

    return out


def write_git_state(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        __import__("json").dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

