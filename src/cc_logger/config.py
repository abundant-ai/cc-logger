from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class LoggerConfig:
    sessions_dir: Path
    claude_projects_dir: Path
    home_root: Optional[Path] = None


def _expand_path(p: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(p))).resolve()


def _resolve_config_path(raw: str, base_dir: Path) -> Path:
    """
    Resolve a path from config:
    - expands ~ and env vars
    - if resulting path is relative, resolves relative to `base_dir`
    """
    expanded = Path(os.path.expandvars(os.path.expanduser(raw)))
    if expanded.is_absolute():
        return expanded.resolve()
    return (base_dir / expanded).resolve()


def load_config(start_dir: Path) -> LoggerConfig:
    """
    Storage policy (simplified): always write to `~/.cc_sessions/` by default.

    Overrides:
    - `CC_LOGGER_SESSIONS_DIR=/absolute/or/relative/path`
    - `CC_LOGGER_CLAUDE_PROJECTS_DIR=...`
    """
    # Start with environment overrides (highest priority)
    claude_projects_dir_env = os.environ.get("CC_LOGGER_CLAUDE_PROJECTS_DIR")
    if isinstance(claude_projects_dir_env, str) and claude_projects_dir_env.strip():
        claude_projects_dir = _expand_path(claude_projects_dir_env.strip())
    else:
        claude_projects_dir = _expand_path("~/.claude/projects")

    # Default sessions directory: always global.
    sessions_dir = _expand_path("~/.cc_sessions")

    # Environment override for sessions_dir
    sessions_dir_env = os.environ.get("CC_LOGGER_SESSIONS_DIR")
    if isinstance(sessions_dir_env, str) and sessions_dir_env.strip():
        # Resolve relative to current working directory (explicit override)
        sessions_dir = _resolve_config_path(sessions_dir_env.strip(), Path.cwd())

    return LoggerConfig(
        sessions_dir=sessions_dir,
        claude_projects_dir=claude_projects_dir,
    )

