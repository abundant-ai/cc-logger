from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class LoggerConfig:
    claude_projects_dir: Path
    home_root: Optional[Path] = None


def _expand_path(p: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(p))).resolve()


def load_config(start_dir: Path) -> LoggerConfig:
    """
    Raw Claude Code logs live under `~/.claude/projects` by default.

    Override:
    - `CC_LOGGER_CLAUDE_PROJECTS_DIR=...`
    """
    # Start with environment overrides (highest priority)
    claude_projects_dir_env = os.environ.get("CC_LOGGER_CLAUDE_PROJECTS_DIR")
    if isinstance(claude_projects_dir_env, str) and claude_projects_dir_env.strip():
        claude_projects_dir = _expand_path(claude_projects_dir_env.strip())
    else:
        claude_projects_dir = _expand_path("~/.claude/projects")

    return LoggerConfig(
        claude_projects_dir=claude_projects_dir,
    )

