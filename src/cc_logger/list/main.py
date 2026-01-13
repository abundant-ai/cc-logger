from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from cc_logger.config import load_config


def _s3_list_session_ids(*, s3: Any, bucket: str, base_prefix: str) -> list[str]:
    """
    Return session ids by listing one level of prefixes under base_prefix.
    Example base_prefix: "claude-code/"
    """
    ids: list[str] = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=base_prefix, Delimiter="/"):
        for cp in page.get("CommonPrefixes", []) or []:
            pfx = cp.get("Prefix")
            if not isinstance(pfx, str):
                continue
            # base_prefix/<id>/
            rest = pfx[len(base_prefix) :] if pfx.startswith(base_prefix) else pfx
            rest = rest.strip("/")
            if rest:
                ids.append(rest)
    return ids


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="cc-logger list")
    p.add_argument("--bucket", default=None, help="If set, list sessions from this S3 bucket instead of local disk.")
    args = p.parse_args(argv)

    if args.bucket:
        bucket = str(args.bucket).strip()
        if not bucket:
            return 2
        prefix = "claude-code/"

        session = boto3.session.Session()
        s3 = session.client("s3", region_name=session.region_name)

        # Ensure bucket exists / accessible
        try:
            s3.head_bucket(Bucket=bucket)
        except ClientError:
            print(f"ERROR: cannot access bucket: {bucket}")
            return 2

        ids = _s3_list_session_ids(s3=s3, bucket=bucket, base_prefix=prefix)
        rows: list[tuple[float, str, str]] = []
        for session_id in ids:
            raw_key = f"{prefix}{session_id}/{session_id}.jsonl"
            # Barebones: all S3 sessions are assumed transformed; only show started time
            # derived from the raw `<id>.jsonl` object's LastModified (same idea as local mtime).
            resp = s3.head_object(Bucket=bucket, Key=raw_key)
            lm = resp.get("LastModified")
            mtime = float(lm.timestamp()) if lm is not None else 0.0
            started = lm.astimezone().strftime("%Y-%m-%d %H:%M:%S") if lm is not None else "?"
            rows.append((mtime, session_id, f"{session_id}\tstarted={started}"))

        rows.sort(key=lambda r: r[0], reverse=True)
        for _mtime, _session_id, line in rows:
            print(line)
        return 0

    cfg = load_config(Path.cwd())
    projects_root = cfg.claude_projects_dir
    if not projects_root.exists():
        print(f"ERROR: Claude projects dir does not exist: {projects_root}")
        return 2

    # Goal: list ALL sessions found locally, whether:
    # - raw-only:   <project>/<id>.jsonl
    # - transformed: <project>/<id>/transformed-logs/session.jsonl
    #
    # Note: Claude only creates the `<id>/` folder when there are subagents.
    # Our transformer will create `<id>/transformed-logs/` even if Claude didn't.
    project_dirs = sorted([p for p in projects_root.iterdir() if p.is_dir()])
    rows: list[tuple[float, str, str]] = []
    # (mtime, project_name, line)
    for proj_dir in project_dirs:
        for jsonl in sorted(proj_dir.glob("*.jsonl")):
            session_id = jsonl.stem
            transformed_session = proj_dir / session_id / "transformed-logs" / "session.jsonl"
            status = "transformed" if transformed_session.exists() else "raw"

            mtime = jsonl.stat().st_mtime
            started = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            rows.append((mtime, session_id, f"{session_id}\tstatus={status}\tstarted={started}"))

    rows.sort(key=lambda r: r[0], reverse=True)
    for _mtime, _session_id, line in rows:
        print(line)
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))

