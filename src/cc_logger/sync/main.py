from __future__ import annotations

import argparse
from pathlib import Path
import sys

import boto3
from botocore.exceptions import ClientError

from cc_logger.config import load_config
from cc_logger.ingest import ingest_session


def main(argv: list[str]) -> int:
    """
    cc-logger sync

    Upload Claude Code logs from ~/.claude/projects to S3.
    Also ensures transformed logs exist locally (derived from raw jsonl) so that
    `cc-logger replay` works directly from S3.

    Expected local structure (per project):
      ~/.claude/projects/<project>/<session-id>.jsonl
      ~/.claude/projects/<project>/<session-id>/subagents/<agent-log>.jsonl

    S3 structure:
      s3://<bucket>/claude-code/<session-id>/<session-id>.jsonl
      s3://<bucket>/claude-code/<session-id>/subagents/<agent-log>.jsonl
      s3://<bucket>/claude-code/<session-id>/transformed-logs/session.jsonl
      s3://<bucket>/claude-code/<session-id>/transformed-logs/metadata.json
      s3://<bucket>/claude-code/<session-id>/transformed-logs/subagents/<agentId>_session.jsonl
    """
    p = argparse.ArgumentParser(prog="cc-logger sync", add_help=True)
    p.add_argument(
        "--all",
        action="store_true",
        help="Sync all projects + all sessions found under the Claude projects dir.",
    )
    p.add_argument(
        "--bucket",
        required=True,
        help="S3 bucket name to upload into.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be uploaded without actually uploading.",
    )

    args = p.parse_args(argv)

    if not args.all:
        print("ERROR: only `cc-logger sync --all` is supported right now.", file=sys.stderr)
        return 2

    cfg = load_config(Path.cwd())
    projects_dir = cfg.claude_projects_dir
    if not projects_dir.exists():
        print(f"ERROR: Claude projects dir does not exist: {projects_dir}", file=sys.stderr)
        return 2

    bucket = str(args.bucket).strip()
    prefix = "claude-code"

    def _iter_projects(base: Path) -> list[Path]:
        return sorted([p for p in base.iterdir() if p.is_dir()])

    # Enumerate sessions once. We use this for dry-run and for uploads.
    sessions: list[tuple[str, Path, Path, Path]] = []
    # Each item: (session_id, jsonl_path, project_dir, session_dir)
    for proj_dir in _iter_projects(projects_dir):
        for jsonl in sorted(proj_dir.glob("*.jsonl")):
            if not jsonl.is_file():
                continue
            session_id = jsonl.stem
            sessions.append((session_id, jsonl, proj_dir, proj_dir / session_id))

    if args.dry_run:
        # Print every key we would create in S3 (no AWS calls).
        # Note: this includes keys for transformed logs that would be generated
        # from raw logs, even if they don't exist on disk yet.
        keys: list[str] = []
        for session_id, jsonl, project_dir, sess_dir in sessions:
            keys.append(f"{prefix}/{session_id}/{session_id}.jsonl")
            if sess_dir.exists() and sess_dir.is_dir():
                for f in sorted([p for p in sess_dir.rglob('*') if p.is_file()]):
                    rel = f.relative_to(sess_dir).as_posix()
                    keys.append(f"{prefix}/{session_id}/{rel}")
            # Predicted transformed outputs (so replay works) ONLY if missing locally.
            transformed_dir = project_dir / session_id / "transformed-logs"
            transformed_main = transformed_dir / "session.jsonl"
            transformed_md = transformed_dir / "metadata.json"
            if not transformed_main.exists():
                keys.append(f"{prefix}/{session_id}/transformed-logs/session.jsonl")
            if not transformed_md.exists():
                keys.append(f"{prefix}/{session_id}/transformed-logs/metadata.json")

            raw_sub = project_dir / session_id / "subagents"
            if raw_sub.exists() and raw_sub.is_dir():
                out_sub = transformed_dir / "subagents"
                for raw_path in sorted(raw_sub.glob("*.jsonl")):
                    agent_id = raw_path.stem
                    predicted = f"{prefix}/{session_id}/transformed-logs/subagents/{agent_id}_session.jsonl"
                    if not (out_sub / f"{agent_id}_session.jsonl").exists():
                        keys.append(predicted)
        for k in sorted(keys):
            print(f"s3://{bucket}/{k}")
        return 0

    session = boto3.session.Session()
    region = session.region_name
    s3 = session.client("s3", region_name=region)

    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as e:  # type: ignore[misc]
        code = e.response["Error"]["Code"]
        if code in ("404", "NoSuchBucket", "NotFound"):
            if region == "us-east-1":
                s3.create_bucket(Bucket=bucket)
            else:
                s3.create_bucket(
                    Bucket=bucket,
                    CreateBucketConfiguration={"LocationConstraint": region}
                )
        else:
            raise

    def _list_existing_keys(*, session_id: str) -> set[str]:
        # List once per session_id so we can avoid head_object per file.
        existing: set[str] = set()
        token: str | None = None
        pfx = f"{prefix}/{session_id}/"
        while True:
            kwargs: dict[str, object] = {"Bucket": bucket, "Prefix": pfx}
            if token:
                kwargs["ContinuationToken"] = token
            resp = s3.list_objects_v2(**kwargs)
            for obj in resp.get("Contents", []) or []:
                k = obj.get("Key")
                if isinstance(k, str) and k:
                    existing.add(k)
            if resp.get("IsTruncated") is True:
                token = resp.get("NextContinuationToken")
                continue
            break
        return existing

    sessions_skipped = 0
    sessions_uploaded = 0
    objects_uploaded = 0
    objects_skipped = 0
    transform_attempted = 0
    transform_succeeded = 0
    transform_failed = 0

    for session_id, jsonl, project_dir, sess_dir in sorted(sessions, key=lambda t: t[0]):
        # Ensure transformed logs exist locally so replay can work from S3.
        transformed_dir = project_dir / session_id / "transformed-logs"
        transformed_main = transformed_dir / "session.jsonl"
        transformed_md = transformed_dir / "metadata.json"
        if not transformed_main.exists() or not transformed_md.exists():
            transform_attempted += 1
            try:
                ingest_session(session_id=session_id, project_dir=project_dir, claude_jsonl_path=jsonl)
                transform_succeeded += 1
            except Exception:
                # Don't block raw sync if transform fails; just report it.
                transform_failed += 1

        existing = _list_existing_keys(session_id=session_id)
        to_upload: list[tuple[Path, str]] = []

        # Raw main session jsonl
        raw_key = f"{prefix}/{session_id}/{session_id}.jsonl"
        to_upload.append((jsonl, raw_key))

        # Everything under the session directory (raw subagents + transformed-logs if present)
        if sess_dir.exists() and sess_dir.is_dir():
            for f in sorted([p for p in sess_dir.rglob("*") if p.is_file()]):
                rel = f.relative_to(sess_dir).as_posix()
                key = f"{prefix}/{session_id}/{rel}"
                to_upload.append((f, key))

        # Decide missing vs already present
        missing: list[tuple[Path, str]] = []
        for path, key in to_upload:
            if key in existing:
                objects_skipped += 1
            else:
                missing.append((path, key))

        if not missing:
            sessions_skipped += 1
            continue

        for path, key in missing:
            s3.upload_file(str(path), bucket, key)
            objects_uploaded += 1
        sessions_uploaded += 1

    print(
        f"Sync complete: bucket=s3://{bucket}/{prefix}/ "
        f"sessions_uploaded={sessions_uploaded} sessions_skipped={sessions_skipped} "
        f"objects_uploaded={objects_uploaded} objects_skipped={objects_skipped} "
        f"transform_attempted={transform_attempted} transform_succeeded={transform_succeeded} transform_failed={transform_failed}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

