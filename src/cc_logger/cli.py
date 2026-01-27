from __future__ import annotations

import sys
from pathlib import Path

from cc_logger.auth.main import main as auth_main


def _upload_cmd(args: list[str]) -> int:
    """Handle upload subcommand."""
    from cc_logger.config import load_config
    from cc_logger.uploader import upload_projects_dir

    if args and args[0] in {"-h", "--help"}:
        print(
            "usage: cc-logger upload [options]\n\n"
            "Manually upload session logs to the backend.\n\n"
            "options:\n"
            "  --all        Upload all sessions (default: most recent only)\n"
            "  --max N      Upload N most recent sessions (default: 1)\n"
        )
        return 0

    # Parse arguments
    max_files = 1
    i = 0
    while i < len(args):
        if args[i] == "--all":
            max_files = 9999  # Effectively all
            i += 1
        elif args[i] == "--max":
            if i + 1 >= len(args):
                print("ERROR: --max requires a number", file=sys.stderr)
                return 2
            try:
                max_files = int(args[i + 1])
            except ValueError:
                print(f"ERROR: invalid number: {args[i + 1]}", file=sys.stderr)
                return 2
            i += 2
        else:
            print(f"ERROR: unknown option: {args[i]}", file=sys.stderr)
            return 2

    cfg = load_config(Path.cwd())

    print(f"Uploading sessions from {cfg.claude_projects_dir}...")
    try:
        upload_projects_dir(projects_dir=cfg.claude_projects_dir, max_files=max_files)
        print("Upload complete.")
        return 0
    except Exception as e:
        print(f"ERROR: upload failed: {e}", file=sys.stderr)
        return 1


def _daemon_cmd(args: list[str]) -> int:
    """Handle daemon subcommands."""
    from cc_logger.daemon import get_daemon_status, is_daemon_running, start_daemon, stop_daemon

    if not args or args[0] in {"-h", "--help"}:
        print(
            "usage: cc-logger daemon <command>\n\n"
            "commands:\n"
            "  start    Start the background file watcher daemon\n"
            "  stop     Stop the background daemon\n"
            "  status   Show daemon status\n"
            "  restart  Restart the daemon\n"
        )
        return 0

    subcmd = args[0]

    if subcmd == "start":
        if is_daemon_running():
            status = get_daemon_status()
            print(f"Daemon already running (PID: {status['pid']})")
            return 0
        pid = start_daemon(detach=True)
        print(f"Daemon started (PID: {pid})")
        return 0

    elif subcmd == "stop":
        if stop_daemon():
            print("Daemon stopped")
            return 0
        else:
            print("Daemon was not running")
            return 0

    elif subcmd == "status":
        status = get_daemon_status()
        if status["running"]:
            print(f"Daemon is running (PID: {status['pid']})")
            if status["log_file"]:
                print(f"Log file: {status['log_file']}")
        else:
            print("Daemon is not running")
        print(f"PID file: {status['pid_file']}")
        return 0

    elif subcmd == "restart":
        if is_daemon_running():
            stop_daemon()
            print("Stopped existing daemon")
        pid = start_daemon(detach=True)
        print(f"Daemon started (PID: {pid})")
        return 0

    elif subcmd == "foreground":
        # Run in foreground for debugging
        print("Running daemon in foreground (Ctrl+C to stop)...")
        from cc_logger.daemon import run_foreground
        return run_foreground()

    else:
        print(f"ERROR: unknown daemon command: {subcmd}", file=sys.stderr)
        return 2


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in {"-h", "--help"}:
        print(
            "usage:\n"
            "  cc-logger auth           Authenticate with the cc-logger backend\n"
            "  cc-logger upload         Manually upload session logs\n"
            "  cc-logger daemon <cmd>   Manage the background file watcher daemon\n\n"
            "This tool uploads your local Claude Code logs automatically.\n\n"
            "The daemon watches ~/.claude/projects/ for changes and uploads in real-time.\n"
            "It starts automatically when you run Claude Code (via hooks).\n\n"
            "upload options:\n"
            "  --all        Upload all sessions\n"
            "  --max N      Upload N most recent sessions\n\n"
            "daemon commands:\n"
            "  start    Start the background daemon\n"
            "  stop     Stop the background daemon\n"
            "  status   Show daemon status\n"
            "  restart  Restart the daemon\n"
        )
        return 0

    cmd, rest = argv[0], argv[1:]

    if cmd == "auth":
        return int(auth_main(rest))

    if cmd == "upload":
        return _upload_cmd(rest)

    if cmd == "daemon":
        return _daemon_cmd(rest)

    print("ERROR: unknown command.\nRun: cc-logger --help\n", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

