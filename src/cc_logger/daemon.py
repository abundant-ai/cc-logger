"""
File watcher daemon for cc-logger.

Monitors ~/.claude/projects/ for file changes and triggers uploads with debouncing.
Runs as a background process, started automatically by the SessionStart hook.
"""
from __future__ import annotations

import atexit
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from cc_logger.config import load_config


# PID file location for daemon management
def _pid_file_path() -> Path:
    return Path.home() / ".config" / "cclogger" / "daemon.pid"


def _log_file_path() -> Path:
    return Path.home() / ".config" / "cclogger" / "daemon.log"


def _log(msg: str) -> None:
    """Write a log message to the daemon log file."""
    log_path = _log_file_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {msg}\n")
    except Exception:
        pass


class DebouncedUploader:
    """
    Debounces upload calls to avoid excessive uploads during rapid file changes.
    """

    def __init__(self, upload_fn: Callable[[], None], delay_seconds: float = 5.0):
        self._upload_fn = upload_fn
        self._delay = delay_seconds
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def trigger(self) -> None:
        """Schedule an upload after the debounce delay."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._delay, self._execute_upload)
            self._timer.daemon = True
            self._timer.start()

    def _execute_upload(self) -> None:
        with self._lock:
            self._timer = None
        try:
            self._upload_fn()
        except Exception as e:
            _log(f"Upload failed: {e}")

    def cancel(self) -> None:
        """Cancel any pending upload."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None


class SessionWatcherHandler(FileSystemEventHandler):
    """
    Handles file system events and triggers debounced uploads.
    """

    def __init__(self, debouncer: DebouncedUploader, projects_dir: Path):
        super().__init__()
        self._debouncer = debouncer
        self._projects_dir = projects_dir

    def _is_relevant_event(self, event: FileSystemEvent) -> bool:
        """Check if the event is relevant for upload triggering."""
        if event.is_directory:
            return False

        path = Path(event.src_path)

        # Only care about JSONL files (session logs)
        if path.suffix != ".jsonl":
            return False

        # Ignore subagents directory changes (they're uploaded with main session)
        if "subagents" in path.parts:
            return False

        # Must be under the projects directory
        try:
            path.relative_to(self._projects_dir)
            return True
        except ValueError:
            return False

    def on_modified(self, event: FileSystemEvent) -> None:
        if self._is_relevant_event(event):
            _log(f"File modified: {event.src_path}")
            self._debouncer.trigger()

    def on_created(self, event: FileSystemEvent) -> None:
        if self._is_relevant_event(event):
            _log(f"File created: {event.src_path}")
            self._debouncer.trigger()


class SessionWatcher:
    """
    File watcher that monitors Claude projects directory for changes.
    """

    def __init__(self, projects_dir: Path, upload_interval: float = 5.0):
        self._projects_dir = projects_dir.expanduser().resolve()
        self._upload_interval = upload_interval
        self._observer: Observer | None = None
        self._debouncer: DebouncedUploader | None = None
        self._running = False

    def _do_upload(self) -> None:
        """Execute the actual upload."""
        from cc_logger.uploader import upload_projects_dir

        _log("Starting upload...")
        try:
            upload_projects_dir(projects_dir=self._projects_dir, max_files=1)
            _log("Upload completed successfully")
        except Exception as e:
            _log(f"Upload error: {e}")

    def start(self) -> None:
        """Start watching the projects directory."""
        if self._running:
            return

        if not self._projects_dir.exists():
            self._projects_dir.mkdir(parents=True, exist_ok=True)

        self._debouncer = DebouncedUploader(self._do_upload, self._upload_interval)
        handler = SessionWatcherHandler(self._debouncer, self._projects_dir)

        self._observer = Observer()
        self._observer.schedule(handler, str(self._projects_dir), recursive=True)
        self._observer.start()
        self._running = True
        _log(f"Started watching: {self._projects_dir}")

    def stop(self) -> None:
        """Stop watching and clean up."""
        if not self._running:
            return

        if self._debouncer:
            self._debouncer.cancel()

        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=5)

        self._running = False
        _log("Stopped watching")

    def wait(self) -> None:
        """Wait for the observer to finish (blocks indefinitely)."""
        if self._observer:
            try:
                while self._running:
                    time.sleep(1)
            except KeyboardInterrupt:
                self.stop()


def _write_pid_file(pid: int) -> None:
    """Write PID to file for daemon management."""
    pid_path = _pid_file_path()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(pid), encoding="utf-8")


def _read_pid_file() -> int | None:
    """Read PID from file. Returns None if file doesn't exist or is invalid."""
    pid_path = _pid_file_path()
    if not pid_path.exists():
        return None
    try:
        return int(pid_path.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None


def _remove_pid_file() -> None:
    """Remove the PID file."""
    pid_path = _pid_file_path()
    try:
        pid_path.unlink(missing_ok=True)
    except Exception:
        pass


def _is_process_running(pid: int) -> bool:
    """Check if a process with the given PID is running."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def is_daemon_running() -> bool:
    """Check if the daemon is currently running."""
    pid = _read_pid_file()
    if pid is None:
        return False
    return _is_process_running(pid)


def get_daemon_status() -> dict[str, object]:
    """Get daemon status information."""
    pid = _read_pid_file()
    running = pid is not None and _is_process_running(pid)

    log_path = _log_file_path()
    log_exists = log_path.exists()

    return {
        "running": running,
        "pid": pid if running else None,
        "pid_file": str(_pid_file_path()),
        "log_file": str(log_path) if log_exists else None,
    }


def start_daemon(detach: bool = True) -> int:
    """
    Start the daemon process.

    Args:
        detach: If True, fork and run in background. If False, run in foreground.

    Returns:
        The PID of the daemon process.
    """
    if is_daemon_running():
        pid = _read_pid_file()
        _log(f"Daemon already running with PID {pid}")
        return pid  # type: ignore

    if detach:
        # Fork to create daemon process
        pid = os.fork()
        if pid > 0:
            # Parent process - return child PID
            return pid

        # Child process - detach from terminal
        os.setsid()

        # Fork again to prevent zombie processes
        pid = os.fork()
        if pid > 0:
            os._exit(0)

        # Redirect standard file descriptors
        sys.stdin.close()
        sys.stdout.close()
        sys.stderr.close()

        # Redirect to log file
        log_path = _log_file_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(log_fd, 1)
        os.dup2(log_fd, 2)

    # Write PID file
    _write_pid_file(os.getpid())

    # Set up cleanup on exit
    atexit.register(_remove_pid_file)

    def handle_signal(signum: int, frame: object) -> None:
        _log(f"Received signal {signum}, shutting down...")
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    # Start watching
    cfg = load_config(Path.cwd())
    watcher = SessionWatcher(cfg.claude_projects_dir)

    try:
        watcher.start()
        _log(f"Daemon started with PID {os.getpid()}")
        watcher.wait()
    finally:
        watcher.stop()
        _remove_pid_file()

    return os.getpid()


def stop_daemon() -> bool:
    """
    Stop the daemon process.

    Returns:
        True if daemon was stopped, False if it wasn't running.
    """
    pid = _read_pid_file()
    if pid is None:
        return False

    if not _is_process_running(pid):
        _remove_pid_file()
        return False

    try:
        os.kill(pid, signal.SIGTERM)
        # Wait for process to terminate
        for _ in range(50):  # Wait up to 5 seconds
            time.sleep(0.1)
            if not _is_process_running(pid):
                break
        else:
            # Force kill if still running
            os.kill(pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass

    _remove_pid_file()
    return True


def run_foreground() -> int:
    """Run the daemon in the foreground (for debugging)."""
    return start_daemon(detach=False)


if __name__ == "__main__":
    # Allow running directly for testing
    run_foreground()
