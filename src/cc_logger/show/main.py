from __future__ import annotations

import argparse
import json
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from cc_logger.config import load_config


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="cc-logger show")
    p.add_argument("--bucket", default=None, help="If set, show files for this session in S3 instead of local disk.")
    p.add_argument("session_id")
    args = p.parse_args(argv)

    session_id = str(args.session_id).strip()
    if not session_id:
        return 2

    if args.bucket:
        bucket = str(args.bucket).strip()
        if not bucket:
            return 2
        prefix = f"claude-code/{session_id}/"

        session = boto3.session.Session()
        s3 = session.client("s3", region_name=session.region_name)

        try:
            s3.head_bucket(Bucket=bucket)
        except ClientError:
            print(f"ERROR: cannot access bucket: {bucket}")
            return 2

        # Print metadata.json (if present)
        md_key = f"{prefix}transformed-logs/metadata.json"
        try:
            obj = s3.get_object(Bucket=bucket, Key=md_key)
            body = obj["Body"].read()
            md = json.loads(body.decode("utf-8"))
            print(json.dumps(md, indent=2, sort_keys=True))
        except ClientError as e:
            if e.response["Error"]["Code"] not in ("404", "NoSuchKey"):
                raise
            print("(no metadata.json)")

        keys: list[str] = []
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for obj in page.get("Contents", []) or []:
                k = obj.get("Key")
                if isinstance(k, str) and k:
                    keys.append(k)

        if not keys:
            print(f"ERROR: session not found in s3://{bucket}/{prefix}")
            return 2

        for k in sorted(keys):
            rel = k[len(prefix) :] if k.startswith(prefix) else k
            if rel:
                print(rel)
        return 0

    cfg = load_config(Path.cwd())
    projects_root = cfg.claude_projects_dir
    if not projects_root.exists():
        print(f"ERROR: Claude projects dir does not exist: {projects_root}")
        return 2

    # Find the owning project directory by locating <project>/<id>.jsonl
    project_dirs = sorted([p for p in projects_root.iterdir() if p.is_dir()])
    project_dir: Path | None = None
    for proj in project_dirs:
        if (proj / f"{session_id}.jsonl").exists():
            project_dir = proj
            break

    if project_dir is None:
        print(f"ERROR: session not found under {projects_root}: {session_id}")
        return 2

    raw = project_dir / f"{session_id}.jsonl"
    sess_dir = project_dir / session_id

    # Print metadata.json (if present)
    md_path = sess_dir / "transformed-logs" / "metadata.json"
    if md_path.exists():
        md = json.loads(md_path.read_text(encoding="utf-8"))
        print(json.dumps(md, indent=2, sort_keys=True))
    else:
        print("(no metadata.json)")

    paths: list[Path] = []
    if raw.exists():
        paths.append(raw)
    if sess_dir.exists() and sess_dir.is_dir():
        paths.extend(sorted([p for p in sess_dir.rglob("*") if p.is_file()]))

    if not paths:
        print(f"ERROR: no files found for session under {project_dir}: {session_id}")
        return 2

    # Barebones: print paths relative to the project directory.
    for pth in sorted({p for p in paths}, key=lambda p: str(p)):
        print(pth.relative_to(project_dir).as_posix())

    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))

