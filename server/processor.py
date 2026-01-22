from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import boto3
from botocore.exceptions import ClientError

from cc_logger.metadata import derive_metadata_from_events
from cc_logger.session_writer import normalize_claude_events_to_session_jsonl


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.environ.get(name)
    if isinstance(v, str) and v.strip():
        return v.strip()
    return default


def _s3_bucket() -> str:
    return str(_env("S3_BUCKET", "cc-sessions"))


def _aws_region() -> Optional[str]:
    return _env("AWS_REGION")


def _admin_s3_client() -> Any:
    return boto3.client("s3", region_name=_aws_region())


def _list_common_prefixes(*, s3: Any, bucket: str, prefix: str) -> list[str]:
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/", MaxKeys=1000)
    out: list[str] = []
    for cp in resp.get("CommonPrefixes", []) or []:
        pfx = cp.get("Prefix") if isinstance(cp, dict) else None
        if isinstance(pfx, str) and pfx:
            out.append(pfx)
    return out


def _list_direct_children(*, s3: Any, bucket: str, prefix: str) -> list[dict[str, Any]]:
    """
    List only objects directly under `prefix` (not recursive), via Delimiter="/".
    """
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/", MaxKeys=1000)
    out: list[dict[str, Any]] = []
    for obj in resp.get("Contents", []) or []:
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _list_all_objects(*, s3: Any, bucket: str, prefix: str, max_keys: int = 5000) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    token: Optional[str] = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
        if token:
            kwargs["ContinuationToken"] = token
        resp = s3.list_objects_v2(**kwargs)
        for obj in resp.get("Contents", []) or []:
            if isinstance(obj, dict):
                out.append(obj)
            if len(out) >= max_keys:
                return out
        if resp.get("IsTruncated") is True:
            token = resp.get("NextContinuationToken")
            continue
        break
    return out


def _read_s3_text(*, s3: Any, bucket: str, key: str) -> str:
    obj = s3.get_object(Bucket=bucket, Key=key)
    body = obj.get("Body")
    data = body.read() if body is not None else b""
    return data.decode("utf-8", errors="replace")


def _parse_jsonl(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except Exception:
            out.append({"type": "parse_error", "raw": ln})
    return out


def _to_jsonl(items: list[dict[str, Any]]) -> str:
    return "\n".join(json.dumps(obj, ensure_ascii=False) for obj in items) + "\n"


def _s3_put_text(*, s3: Any, bucket: str, key: str, body: str, content_type: str) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=body.encode("utf-8"), ContentType=content_type)


def _head_mtime(*, s3: Any, bucket: str, key: str) -> Optional[float]:
    try:
        resp = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        code = (e.response.get("Error") or {}).get("Code")
        if code in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise
    lm = resp.get("LastModified")
    return float(lm.timestamp()) if lm is not None else None


def process_s3_transforms(*, max_sessions: int = 25) -> dict[str, Any]:
    """
    Scan S3 for raw Claude sessions and ensure transformed artifacts exist and are up-to-date.
    Returns a summary suitable for logging/HTTP response.
    """
    bucket = _s3_bucket()
    s3 = _admin_s3_client()
    max_sessions = max(1, min(200, int(max_sessions)))

    processed: list[dict[str, str]] = []
    skipped = 0

    # Users are top-level prefixes: <user_id>/
    user_prefixes = _list_common_prefixes(s3=s3, bucket=bucket, prefix="")
    users = sorted({p.strip("/").split("/", 1)[0] for p in user_prefixes if isinstance(p, str) and p.strip("/")})

    for user_id in users:
        base_user = f"{user_id}/claude-projects/"
        proj_prefixes = _list_common_prefixes(s3=s3, bucket=bucket, prefix=base_user)
        projects: list[str] = []
        for pfx in proj_prefixes:
            if not isinstance(pfx, str) or not pfx.startswith(base_user):
                continue
            rest = pfx[len(base_user) :].strip("/")
            if rest:
                projects.append(rest)
        projects = sorted(set(projects))

        for project in projects:
            base = f"{user_id}/claude-projects/{project}/"

            # Find raw session files directly under the project directory: <session_id>.jsonl
            objs = _list_direct_children(s3=s3, bucket=bucket, prefix=base)
            raw_keys: list[tuple[str, float]] = []
            for obj in objs:
                key = obj.get("Key")
                if not isinstance(key, str) or not key.startswith(base) or not key.endswith(".jsonl"):
                    continue
                rel = key[len(base) :]
                if "/" in rel:
                    continue
                sid = rel.rsplit(".", 1)[0]
                if not sid:
                    continue
                lm = obj.get("LastModified")
                mtime = float(lm.timestamp()) if lm is not None else 0.0
                raw_keys.append((sid, mtime))

            # Newest first
            raw_keys.sort(key=lambda t: t[1], reverse=True)

            for session_id, raw_mtime in raw_keys:
                if len(processed) >= max_sessions:
                    return {
                        "bucket": bucket,
                        "processed": processed,
                        "skipped": skipped,
                        "truncated": True,
                    }

                raw_key = f"{base}{session_id}.jsonl"
                transformed_key = f"{base}{session_id}/transformed-logs/session.jsonl"
                transformed_mtime = _head_mtime(s3=s3, bucket=bucket, key=transformed_key)

                if transformed_mtime is not None and transformed_mtime >= raw_mtime:
                    skipped += 1
                    continue

                # Transform main session
                raw_text = _read_s3_text(s3=s3, bucket=bucket, key=raw_key)
                events = _parse_jsonl(raw_text)
                normalized = normalize_claude_events_to_session_jsonl(events)

                _s3_put_text(
                    s3=s3,
                    bucket=bucket,
                    key=transformed_key,
                    body=_to_jsonl(normalized),
                    content_type="application/x-ndjson; charset=utf-8",
                )

                md = derive_metadata_from_events(session_id=session_id, source_path=Path(raw_key), events=events)
                md_key = f"{base}{session_id}/transformed-logs/metadata.json"
                _s3_put_text(
                    s3=s3,
                    bucket=bucket,
                    key=md_key,
                    body=json.dumps(md.__dict__, indent=2, sort_keys=True) + "\n",
                    content_type="application/json; charset=utf-8",
                )

                # Transform subagents (if present)
                sub_prefix = f"{base}{session_id}/subagents/"
                sub_objs = _list_all_objects(s3=s3, bucket=bucket, prefix=sub_prefix, max_keys=5000)
                for sobj in sub_objs:
                    skey = sobj.get("Key")
                    if not isinstance(skey, str) or not skey.endswith(".jsonl"):
                        continue
                    name = skey.rsplit("/", 1)[-1]
                    agent_id = name.rsplit(".", 1)[0]
                    if not agent_id:
                        continue
                    stext = _read_s3_text(s3=s3, bucket=bucket, key=skey)
                    sevents = _parse_jsonl(stext)
                    snorm = normalize_claude_events_to_session_jsonl(sevents)
                    out_key = f"{base}{session_id}/transformed-logs/subagents/{agent_id}_session.jsonl"
                    _s3_put_text(
                        s3=s3,
                        bucket=bucket,
                        key=out_key,
                        body=_to_jsonl(snorm),
                        content_type="application/x-ndjson; charset=utf-8",
                    )

                processed.append({"user_id": user_id, "project": project, "session_id": session_id})

    return {"bucket": bucket, "processed": processed, "skipped": skipped, "truncated": False}

