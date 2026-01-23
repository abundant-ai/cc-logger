from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ShellInfo:
    shell_path: str | None
    shell_name: str
    rc_file: Path


def detect_shell_info() -> ShellInfo:
    shell_path = os.environ.get("SHELL") or None
    shell_name = Path(shell_path).name if shell_path else "unknown"

    home = Path.home()
    if shell_name == "zsh":
        rc = home / ".zshrc"
    elif shell_name == "bash":
        rc = home / ".bashrc"
    else:
        rc = home / ".profile"

    return ShellInfo(shell_path=shell_path, shell_name=shell_name, rc_file=rc)


def render_shell_fix(*, shadow_fix: bool = False) -> str:
    """
    Render shell code intended to be sourced, e.g.:
      source <(cc-logger shell-fix)

    Default is non-destructive: it does NOT touch aliases/functions.
    """
    lines: list[str] = []
    if shadow_fix:
        lines.append("unset -f claude 2>/dev/null || true")
        lines.append("unalias claude 2>/dev/null || true")
    lines.append('export PATH="$HOME/.local/bin:$PATH"')
    lines.append("hash -r 2>/dev/null || true")
    lines.append("rehash 2>/dev/null || true")
    return "\n".join(lines) + "\n"


def render_persist_instructions() -> str:
    """
    Render *instructions* (not auto-edit) for persisting PATH changes.
    Safe to run via `source <(...)` because it only prints via echo.
    """
    info = detect_shell_info()
    rc = info.rc_file
    line = 'export PATH="$HOME/.local/bin:$PATH"'
    return (
        f'echo "To persist PATH for future shells, add this line to {rc}:"\n'
        f'echo "  {line}"\n'
        f'echo ""\n'
        f'echo "One way (appends):"\n'
        f'echo "  printf \\"\\\\n# cc-logger\\\\n{line}\\\\n\\" >> \\"{rc}\\""\n'
    )

