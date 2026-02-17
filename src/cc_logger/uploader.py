from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3

from cc_logger.auth.main import _api_base_url, _http_json, _load_config, _load_refresh_token


def upload_transcript_path(*, transcript_path: Path, projects_dir: Path) -> None:
    """
    Upload the *specific* Claude transcript file, plus any per-session artifacts:
    - everything under <project>/<session_id>/ (some tool results land here, incl. subagents)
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

    tp = transcript_path.expanduser().resolve()
    if not tp.exists() or not tp.is_file():
        raise RuntimeError(f"transcript_path not found: {tp}")

    try:
        rel = tp.relative_to(root).as_posix()
    except Exception as e:
        raise RuntimeError(f"transcript_path is not under projects_dir: transcript={tp} projects_dir={root}") from e

    s3 = _s3_client_from_sts(sts)
    base_key = f"{prefix}claude-projects/"

    s3.upload_file(str(tp), bucket, f"{base_key}{rel}")

    project_dir = tp.parent
    session_id = tp.stem

    # Upload any other session-scoped artifacts (best-effort).
    # Claude sometimes stores large tool outputs or attachments under <session_id>/.
    session_dir = project_dir / session_id
    if session_dir.exists() and session_dir.is_dir():
        for p in sorted(session_dir.rglob("*")):
            if not p.is_file():
                continue
            try:
                relx = p.relative_to(root).as_posix()
            except Exception:
                continue
            s3.upload_file(str(p), bucket, f"{base_key}{relx}")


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
