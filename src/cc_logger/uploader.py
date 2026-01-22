from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3

from cc_logger.auth.main import _api_base_url, _http_json, _load_config, _load_refresh_token


def _s3_client_from_sts(sts_payload: dict[str, Any]) -> Any:
    return boto3.client(
        "s3",
        aws_access_key_id=sts_payload.get("access_key_id"),
        aws_secret_access_key=sts_payload.get("secret_access_key"),
        aws_session_token=sts_payload.get("session_token"),
    )

def _sts_payload() -> dict[str, Any]:
    cfg = _load_config()
    base = _api_base_url(cfg)
    rt = _load_refresh_token()
    if not isinstance(rt, str) or not rt.strip():
        raise RuntimeError("missing refresh_token (run: cc-logger auth)")
    tr = _http_json("POST", f"{base}/token/refresh", payload={"refresh_token": rt.strip()})
    access_token = tr.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise RuntimeError("bad refresh response: access_token")
    sts = _http_json("POST", f"{base}/sts/issue", payload={}, headers={"Authorization": f"Bearer {access_token.strip()}"})
    return sts


def upload_projects_dir(*, projects_dir: Path) -> None:
    """
    Upload the entire ~/.claude/projects tree to S3.
    This avoids session-id ambiguity for --continue/--resume.
    """
    sts = _sts_payload()
    bucket = sts.get("bucket")
    prefix = sts.get("prefix")
    if not isinstance(bucket, str) or not bucket.strip():
        raise RuntimeError("bad sts response: bucket")
    if not isinstance(prefix, str):
        prefix = ""
    prefix = prefix.lstrip("/")
    if prefix and not prefix.endswith("/"):
        prefix += "/"

    root = projects_dir.expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise RuntimeError(f"projects_dir not found: {root}")

    s3 = _s3_client_from_sts(sts)
    base_key = f"{prefix}claude-projects/"

    for f in sorted([p for p in root.rglob("*") if p.is_file()]):
        rel = f.relative_to(root).as_posix()
        s3.upload_file(str(f), bucket, f"{base_key}{rel}")

