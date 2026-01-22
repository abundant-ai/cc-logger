from __future__ import annotations

import json
import os
import secrets
import string
import time
import hashlib
from pathlib import Path
from typing import Any, Optional

import boto3
import jwt
import re
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from server.store import load_store


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.environ.get(name)
    if isinstance(v, str) and v.strip():
        return v.strip()
    return default


def _now() -> int:
    return int(time.time())


def _base_url_from_request(request: Request) -> str:
    # Prefer explicit override, else derive from the request (works on Vercel).
    v = _env("BASE_URL")
    if v:
        return v.rstrip("/")
    # Vercel provides this env var; it's the most reliable base.
    vercel_url = _env("VERCEL_URL")
    if vercel_url:
        return f"https://{vercel_url}".rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _db_path() -> Path:
    return Path(_env("DB_PATH", str(Path(__file__).with_name("db.sqlite3"))) or "db.sqlite3").expanduser().resolve()


def _jwt_secret() -> str:
    sec = _env("JWT_SECRET")
    if not sec:
        raise RuntimeError("JWT_SECRET is required")
    return sec


def _s3_bucket() -> str:
    return str(_env("S3_BUCKET", "cc-sessions"))


def _aws_region() -> Optional[str]:
    return _env("AWS_REGION")


def _assume_role_arn() -> str:
    arn = _env("STS_ASSUME_ROLE_ARN")
    if not arn:
        raise RuntimeError("STS_ASSUME_ROLE_ARN is required")
    return arn


def _random_user_code() -> str:
    # ABCD-EFGH
    letters = string.ascii_uppercase
    a = "".join(secrets.choice(letters) for _ in range(4))
    b = "".join(secrets.choice(letters) for _ in range(4))
    return f"{a}-{b}"


def _random_device_code() -> str:
    return secrets.token_urlsafe(32)


store = load_store(db_path=_db_path())
app = FastAPI()

@app.get("/")
def root() -> dict[str, str]:
    return {"ok": "true"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _hash_refresh_token(refresh_token: str) -> str:
    # Minimal: HMAC-ish using JWT secret as key material.
    s = (_jwt_secret() + refresh_token).encode("utf-8")
    return hashlib.sha256(s).hexdigest()


def _access_token_hours() -> int:
    v = _env("ACCESS_TOKEN_HOURS")
    try:
        n = int(v) if v else 6
    except Exception:
        n = 6
    return max(1, min(12, n))


def _jwt_issue(*, user_id: str, days: int = 3650) -> str:
    exp = _now() + days * 24 * 3600
    payload = {"sub": user_id, "exp": exp}
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")

def _jwt_issue_access(*, user_id: str) -> str:
    exp = _now() + _access_token_hours() * 3600
    payload = {"sub": user_id, "exp": exp, "typ": "access"}
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def _jwt_user_id(token: str) -> str:
    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=["HS256"])
    except Exception:
        raise HTTPException(status_code=401, detail="invalid api_token")
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(status_code=401, detail="invalid api_token")
    return sub


@app.post("/device/start")
def device_start(request: Request) -> dict[str, Any]:
    device_code = _random_device_code()
    user_code = _random_user_code()
    expires_in = 600
    interval = 2
    store.create_device(device_code=device_code, user_code=user_code, expires_at=_now() + expires_in)
    return {
        "device_code": device_code,
        "user_code": user_code,
        "verification_url": f"{_base_url_from_request(request)}/device",
        "expires_in": expires_in,
        "interval": interval,
    }


@app.get("/device", response_class=HTMLResponse)
def device_page(user_code: Optional[str] = None) -> HTMLResponse:
    code = (user_code or "").strip().upper()
    body = f"""
<!doctype html>
<html>
  <head><meta charset="utf-8"><title>cc-logger device login</title></head>
  <body style="font-family: system-ui; max-width: 720px; margin: 40px auto;">
    <h2>cc-logger device login</h2>
    <p>Choose a username to link this device.</p>
    <form method="POST" action="/device/approve">
      <input type="hidden" name="user_code" value="{code}" />
      <br/><br/>
      <label>Username</label><br/>
      <input name="user_id" placeholder="yourname" style="font-size:16px; padding:8px; width: 220px;" />
      <br/><br/>
      <button type="submit" style="font-size:16px; padding:10px 14px;">Approve</button>
    </form>
  </body>
</html>
"""
    return HTMLResponse(content=body, status_code=200)


@app.post("/device/approve", response_class=HTMLResponse)
async def device_approve(request: Request) -> HTMLResponse:
    form = await request.form()
    user_code = str(form.get("user_code") or "").strip().upper()
    user_id = str(form.get("user_id") or "").strip()
    if not user_code or not user_id:
        raise HTTPException(status_code=400, detail="missing user_code or user_id")
    ok = store.approve(user_code=user_code, user_id=user_id)
    if not ok:
        return HTMLResponse("<h3>Invalid or already-approved code.</h3>", status_code=400)
    return HTMLResponse("<h3>Approved. You can return to the CLI.</h3>", status_code=200)


@app.post("/device/poll")
async def device_poll(payload: dict[str, Any]) -> Any:
    device_code = payload.get("device_code")
    if not isinstance(device_code, str) or not device_code.strip():
        raise HTTPException(status_code=400, detail="missing device_code")
    rec = store.get_by_device_code(device_code.strip())
    if rec is None:
        raise HTTPException(status_code=404, detail="unknown device_code")
    if _now() > rec.expires_at:
        raise HTTPException(status_code=410, detail="expired")
    if rec.status == "pending":
        raise HTTPException(status_code=428, detail={"status": "pending"})
    if rec.status in {"authorized", "consumed"}:
        if not rec.user_id:
            raise HTTPException(status_code=500, detail="missing user_id")
        # Return refresh_token only once. We never store plaintext refresh tokens.
        if rec.refresh_token_hash:
            raise HTTPException(status_code=409, detail={"status": "consumed"})
        refresh_token = secrets.token_urlsafe(48)
        rth = _hash_refresh_token(refresh_token)
        store.mark_refresh_issued(device_code=rec.device_code, user_id=rec.user_id, refresh_token_hash=rth)
        return {"refresh_token": refresh_token, "user_id": rec.user_id}
    raise HTTPException(status_code=500, detail="unknown status")


@app.post("/token/refresh")
def token_refresh(payload: dict[str, Any]) -> dict[str, Any]:
    rt = payload.get("refresh_token")
    if not isinstance(rt, str) or not rt.strip():
        raise HTTPException(status_code=400, detail="missing refresh_token")
    user_id = store.user_id_for_refresh_hash(_hash_refresh_token(rt.strip()))
    if not user_id:
        raise HTTPException(status_code=401, detail="invalid refresh_token")
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", user_id):
        raise HTTPException(status_code=400, detail="invalid user_id")
    access_token = _jwt_issue_access(user_id=user_id)
    return {"access_token": access_token, "expires_in": _access_token_hours() * 3600}


def _session_policy_for_user(*, user_id: str, bucket: str) -> str:
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "WriteOnlyToUserPrefix",
                "Effect": "Allow",
                "Action": [
                    "s3:PutObject",
                    "s3:AbortMultipartUpload",
                ],
                "Resource": f"arn:aws:s3:::{bucket}/{user_id}/*",
            },
            {
                "Sid": "MultipartOps",
                "Effect": "Allow",
                "Action": [
                    "s3:ListBucketMultipartUploads",
                    "s3:ListMultipartUploadParts",
                ],
                "Resource": [
                    f"arn:aws:s3:::{bucket}",
                    f"arn:aws:s3:::{bucket}/{user_id}/*",
                ],
            },
        ],
    }
    return json.dumps(policy)


@app.post("/sts/issue")
def sts_issue(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing Authorization")
    token = authorization.split(" ", 1)[1].strip()
    user_id = _jwt_user_id(token)
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", user_id):
        raise HTTPException(status_code=400, detail="invalid user_id")

    bucket = _s3_bucket()
    role_arn = _assume_role_arn()
    region = _aws_region()

    sess_name = f"cc-logger-{user_id}-{_now()}"
    sts = boto3.client("sts", region_name=region)
    resp = sts.assume_role(
        RoleArn=role_arn,
        RoleSessionName=sess_name[:64],
        DurationSeconds=3600,
        Policy=_session_policy_for_user(user_id=user_id, bucket=bucket),
    )
    creds = resp.get("Credentials") or {}
    return {
        "access_key_id": creds.get("AccessKeyId"),
        "secret_access_key": creds.get("SecretAccessKey"),
        "session_token": creds.get("SessionToken"),
        "expiration": creds.get("Expiration").isoformat().replace("+00:00", "Z") if creds.get("Expiration") else None,
        "bucket": bucket,
        "prefix": f"{user_id}/",
    }

