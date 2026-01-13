from __future__ import annotations

import sys

from cc_logger.list.main import main as list_main
from cc_logger.replay.main import main as replay_main
from cc_logger.run.main import main as run_main
from cc_logger.sync.main import main as sync_main
from cc_logger.show.main import main as show_main


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage: cc-logger <command> [args]\n\n"
            "commands:\n"
            "  run   Run/ingest sessions\n"
            "  list  List sessions\n"
            "  replay Replay a session UI from transformed logs in S3\n"
            "  sync  Sync sessions to S3 (auto-generates transformed logs if missing)\n"
            "  show  Show session metadata\n\n"
            "examples:\n"
            "  cc-logger run \"task\"\n"
            "  cc-logger list\n"
            "  cc-logger replay --bucket <bucket> <session-id>\n"
            "  cc-logger sync --help\n"
            "  cc-logger show <session-id>\n"
        )
        return 0

    cmd, rest = argv[0], argv[1:]
    if cmd == "run":
        return int(run_main(rest))
    if cmd == "list":
        return int(list_main(rest))
    if cmd == "replay":
        return int(replay_main(rest))
    if cmd == "sync":
        return int(sync_main(rest))
    if cmd == "show":
        return int(show_main(rest))

    print(f"ERROR: unknown command: {cmd}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

