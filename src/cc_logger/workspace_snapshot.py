from __future__ import annotations

from pathlib import Path
import tarfile
import tempfile
import os


def create_workspace_snapshot_tar_gz(
    *,
    src_dir: Path,
    dst_tar_gz: Path,
) -> None:
    """
    Create a tar.gz of the workspace (src_dir).
    """
    src_dir = src_dir.resolve()
    dst_tar_gz.parent.mkdir(parents=True, exist_ok=True)

    with tarfile.open(dst_tar_gz, "w:gz") as tar:
        tar.add(src_dir, arcname=".", recursive=True)


def create_temp_workspace_snapshot_tar_gz(
    *,
    src_dir: Path,
) -> Path:
    """
    Create a tar.gz snapshot in a temp file and return the path.
    """
    fd, tmp = tempfile.mkstemp(prefix="cc-logger-workspace-", suffix=".tar.gz")
    os.close(fd)
    Path(tmp).unlink(missing_ok=True)
    dst = Path(tmp)
    create_workspace_snapshot_tar_gz(src_dir=src_dir, dst_tar_gz=dst)
    return dst

