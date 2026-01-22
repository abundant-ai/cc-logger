from __future__ import annotations

import sys

from cc_logger.auth.main import main as auth_main


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage:\n"
            "  cc-logger auth\n\n"
            "This tool uploads your local Claude Code logs automatically.\n\n"
            "setup:\n"
            "  1) Authenticate once:\n"
            "     - Run: cc-logger auth\n"
            "  2) Verify Claude is configured correctly:\n"
            "     - Run: which -a claude\n"
            "     - You should see TWO entries: the shim first, then the real Claude binary.\n"
            "     - If you only see one entry, install/fix your Claude Code CLI so a real `claude` exists on PATH.\n"
        )
        return 0

    cmd, rest = argv[0], argv[1:]
    if cmd == "auth":
        return int(auth_main(rest))

    print("ERROR: unknown command.\nRun: cc-logger auth\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

