from __future__ import annotations

import sys

from cc_logger.auth.main import main as auth_main
from cc_logger.shell_fix import render_persist_instructions, render_shell_fix


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage:\n"
            "  cc-logger auth\n"
            "  cc-logger shell-fix\n\n"
            "This tool uploads your local Claude Code logs automatically.\n\n"
            "setup:\n"
            "  1) Authenticate once:\n"
            "     - Run: cc-logger auth\n"
            "  2) Ensure your current shell uses the shim:\n"
            "     - Run: source <(cc-logger shell-fix)\n"
            "     - Then: which -a claude\n"
            "     - You should see TWO entries: the shim first, then the real Claude binary.\n"
        )
        return 0

    cmd, rest = argv[0], argv[1:]
    if cmd == "auth":
        return int(auth_main(rest))
    if cmd == "shell-fix":
        shadow_fix = "--shadow-fix" in rest
        persist = "--persist" in rest
        if persist:
            sys.stdout.write(render_persist_instructions())
            return 0
        sys.stdout.write(render_shell_fix(shadow_fix=shadow_fix))
        return 0

    print("ERROR: unknown command.\nRun: cc-logger auth\n", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

