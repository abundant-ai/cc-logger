from __future__ import annotations

import json
import os
import secrets
import sqlite3
import string
import time
from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Optional

import boto3
import jwt
import re
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.environ.get(name)
    if isinstance(v, str) and v.strip():
        return v.strip()
    return default


def _now() -> int:
    return int(time.time())


def _base_url() -> str:
    return str(_env("BASE_URL", "http://localhost:8000")).rstrip("/")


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


@dataclass(frozen=True)
class DeviceRecord:
    device_code: str
    user_code: str
    expires_at: int
    status: str  # pending | authorized | consumed
    user_id: Optional[str]
    api_token: Optional[str]
    refresh_token_hash: Optional[str]


class DeviceStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS device_codes (
                  device_code TEXT PRIMARY KEY,
                  user_code TEXT UNIQUE NOT NULL,
                  expires_at INTEGER NOT NULL,
                  status TEXT NOT NULL,
                  user_id TEXT,
                  api_token TEXT,
                  refresh_token_hash TEXT
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_device_codes_user_code ON device_codes(user_code)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS refresh_tokens (
                  refresh_token_hash TEXT PRIMARY KEY,
                  user_id TEXT NOT NULL,
                  created_at INTEGER NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user_id ON refresh_tokens(user_id)")

    def create(self, *, device_code: str, user_code: str, expires_at: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO device_codes(device_code, user_code, expires_at, status, user_id, api_token, refresh_token_hash) "
                "VALUES (?, ?, ?, 'pending', NULL, NULL, NULL)",
                (device_code, user_code, int(expires_at)),
            )

    def get_by_device_code(self, device_code: str) -> Optional[DeviceRecord]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM device_codes WHERE device_code = ?", (device_code,)).fetchone()
        if not row:
            return None
        return DeviceRecord(
            device_code=str(row["device_code"]),
            user_code=str(row["user_code"]),
            expires_at=int(row["expires_at"]),
            status=str(row["status"]),
            user_id=(str(row["user_id"]) if row["user_id"] is not None else None),
            api_token=(str(row["api_token"]) if row["api_token"] is not None else None),
            refresh_token_hash=(str(row["refresh_token_hash"]) if row["refresh_token_hash"] is not None else None),
        )

    def get_by_user_code(self, user_code: str) -> Optional[DeviceRecord]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM device_codes WHERE user_code = ?", (user_code,)).fetchone()
        if not row:
            return None
        return DeviceRecord(
            device_code=str(row["device_code"]),
            user_code=str(row["user_code"]),
            expires_at=int(row["expires_at"]),
            status=str(row["status"]),
            user_id=(str(row["user_id"]) if row["user_id"] is not None else None),
            api_token=(str(row["api_token"]) if row["api_token"] is not None else None),
            refresh_token_hash=(str(row["refresh_token_hash"]) if row["refresh_token_hash"] is not None else None),
        )

    def approve(self, *, user_code: str, user_id: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "UPDATE device_codes SET status='authorized', user_id=? "
                "WHERE user_code=? AND status='pending'",
                (user_id, user_code),
            )
            return bool(row.rowcount)

    def consume(self, *, device_code: str, api_token: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE device_codes SET status='consumed', api_token=? WHERE device_code=?",
                (api_token, device_code),
            )

    def set_refresh_token_hash(self, *, device_code: str, refresh_token_hash: str, user_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE device_codes SET refresh_token_hash=? WHERE device_code=?",
                (refresh_token_hash, device_code),
            )
            conn.execute(
                "INSERT OR REPLACE INTO refresh_tokens(refresh_token_hash, user_id, created_at) VALUES (?, ?, ?)",
                (refresh_token_hash, user_id, _now()),
            )

    def user_id_for_refresh_hash(self, refresh_token_hash: str) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT user_id FROM refresh_tokens WHERE refresh_token_hash=?",
                (refresh_token_hash,),
            ).fetchone()
        if not row:
            return None
        uid = row["user_id"]
        return str(uid) if uid is not None else None


store = DeviceStore(_db_path())
app = FastAPI()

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
def device_start() -> dict[str, Any]:
    device_code = _random_device_code()
    user_code = _random_user_code()
    expires_in = 600
    interval = 2
    store.create(device_code=device_code, user_code=user_code, expires_at=_now() + expires_in)
    return {
        "device_code": device_code,
        "user_code": user_code,
        "verification_url": f"{_base_url()}/device",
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
        store.set_refresh_token_hash(device_code=rec.device_code, refresh_token_hash=rth, user_id=rec.user_id)
        store.consume(device_code=rec.device_code, api_token="")  # legacy column; unused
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

