from __future__ import annotations


def render_shell_fix() -> str:
    """
    Render shell code intended to be sourced, e.g.:
      source <(cc-logger shell-fix)
    """
    lines: list[str] = []
    lines.append("unset -f claude 2>/dev/null || true")
    lines.append("unalias claude 2>/dev/null || true")
    lines.append('export PATH="$HOME/.local/bin:$PATH"')
    lines.append("hash -r 2>/dev/null || true")
    lines.append("rehash 2>/dev/null || true")
    return "\n".join(lines) + "\n"
