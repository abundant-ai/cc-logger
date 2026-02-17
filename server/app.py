from __future__ import annotations

import json
import os
import secrets
import string
import time
import hashlib
import base64
from pathlib import Path
from typing import Any, Optional

import boto3
import jwt
import re
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from server.store import load_store
from server.replay_ui import render_replay_html
from server.processor import process_s3_transforms

try:
    import redis  # type: ignore
except Exception:  # pragma: no cover
    redis = None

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


def _admin_basic_user() -> Optional[str]:
    return _env("ADMIN_BASIC_USER")


def _admin_basic_pass() -> Optional[str]:
    return _env("ADMIN_BASIC_PASS")


def _require_admin_basic(authorization: Optional[str]) -> str:
    """
    Admin auth for dashboard/API.
    Uses HTTP Basic so it works naturally in a browser.
    """
    user = _admin_basic_user()
    pw = _admin_basic_pass()
    if not user or not pw:
        raise HTTPException(status_code=500, detail="admin auth not configured")
    if not authorization or not authorization.startswith("Basic "):
        raise HTTPException(
            status_code=401,
            detail="missing admin auth",
            headers={"WWW-Authenticate": 'Basic realm="cc-logger admin"'},
        )
    raw = authorization.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(raw.encode("utf-8")).decode("utf-8", errors="replace")
    except Exception:
        raise HTTPException(status_code=401, detail="invalid admin auth")
    if ":" not in decoded:
        raise HTTPException(status_code=401, detail="invalid admin auth")
    u, p = decoded.split(":", 1)
    if u != user or p != pw:
        raise HTTPException(
            status_code=401,
            detail="invalid admin auth",
            headers={"WWW-Authenticate": 'Basic realm="cc-logger admin"'},
        )
    return u


def _admin_s3_bucket() -> str:
    # Default to the same bucket clients upload into.
    return str(_env("ADMIN_S3_BUCKET", _s3_bucket()))


def _admin_s3_client() -> Any:
    """
    Admin S3 client uses the server's AWS credentials (not the user's STS creds).
    Requires read access to the bucket.
    """
    return boto3.client("s3", region_name=_aws_region())


def _audit(event: str, *, actor: str, details: dict[str, Any]) -> None:
    # Minimal audit trail in Vercel logs.
    try:
        rec = {"ts": _now(), "event": event, "actor": actor, "details": details}
        print(json.dumps(rec, sort_keys=True))
    except Exception:
        pass


def _admin_validate_user_id(user_id: str) -> str:
    u = str(user_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", u):
        raise HTTPException(status_code=400, detail="invalid user_id")
    return u


def _admin_validate_project(project: str) -> str:
    p = str(project or "").strip()
    # Claude project dirs are encoded; keep this permissive but safe for path building.
    if not re.fullmatch(r"[a-zA-Z0-9._=-]{1,256}", p):
        raise HTTPException(status_code=400, detail="invalid project")
    return p


def _admin_validate_session_id(session_id: str) -> str:
    s = str(session_id or "").strip()
    # Commonly UUID; allow a bit more in case Claude changes.
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", s):
        raise HTTPException(status_code=400, detail="invalid session_id")
    return s


def _s3_list_keys(*, s3: Any, bucket: str, prefix: str, max_keys: int = 5000) -> list[dict[str, Any]]:
    """
    List objects under a prefix. Returns list of dicts with at least Key/LastModified/Size.
    Hard-capped to avoid runaway scans in serverless.
    """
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


def _s3_list_common_prefixes(*, s3: Any, bucket: str, prefix: str) -> list[str]:
    """
    List one level of prefixes under `prefix` using Delimiter="/".
    """
    resp = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, Delimiter="/", MaxKeys=1000)
    cps: list[str] = []
    for cp in resp.get("CommonPrefixes", []) or []:
        pfx = cp.get("Prefix") if isinstance(cp, dict) else None
        if isinstance(pfx, str) and pfx:
            cps.append(pfx)
    return cps


def _s3_read_text(*, s3: Any, bucket: str, key: str) -> str:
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

def _cron_secret() -> Optional[str]:
    return _env("CRON_SECRET")


def _require_cron(request: Request) -> None:
    """
    Protect cron endpoint.
    - Allow Vercel Cron requests.
    - Otherwise, require CRON_SECRET via header `x-cc-cron-secret` or query param `cron_secret` (if set).
    """
    if request.headers.get("x-vercel-cron"):
        return
    ua = request.headers.get("user-agent") or ""
    if isinstance(ua, str) and ua.lower().startswith("vercel-cron/"):
        return

    sec = _cron_secret()
    if not sec:
        # If not configured, allow.
        return
    q = request.query_params.get("cron_secret") if request.query_params else None
    h = request.headers.get("x-cc-cron-secret")
    if (isinstance(q, str) and q.strip() == sec) or (isinstance(h, str) and h.strip() == sec):
        return
    raise HTTPException(status_code=401, detail="missing cron secret")

def _cron_lock_key() -> str:
    return "cc:cron:process"


def _cron_try_acquire_lock(*, ttl_seconds: int = 55) -> bool:
    """
    Ensure the cron processor runs at most once per minute (Redis/KV lock).
    """
    ru = os.environ.get("REDIS_URL") or os.environ.get("KV_REDIS_URL")
    if not (isinstance(ru, str) and ru.strip()):
        return True
    if redis is None:
        return True
    r = redis.Redis.from_url(ru.strip(), decode_responses=True)
    return bool(r.set(_cron_lock_key(), str(_now()), nx=True, ex=max(1, int(ttl_seconds))))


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
    # Enforce a conservative username format to avoid weird inputs being persisted.
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", user_id):
        return HTMLResponse("<h3>Invalid username. Use letters/numbers/._- (max 64).</h3>", status_code=400)
    # Enforce unique usernames (one-time claim).
    if not store.claim_user_id(user_id=user_id):
        return HTMLResponse("<h3>Username already taken. Choose a different one.</h3>", status_code=409)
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


@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard(authorization: Optional[str] = Header(default=None)) -> HTMLResponse:
    """
    Simple monitoring dashboard.
    Auto-refreshes by polling /admin/api/sessions.
    """
    admin_user = _require_admin_basic(authorization)
    _audit("admin_dashboard", actor=admin_user, details={})
    body = """
<!doctype html>
<html>
  <head>
    <meta charset="utf-8">
    <title>cc-logger admin</title>
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <style>
      body { font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; max-width: 1100px; margin: 28px auto; padding: 0 16px; }
      code { background: #f6f6f6; padding: 2px 6px; border-radius: 6px; }
      .muted { color: #666; }
      details { border: 1px solid #eee; border-radius: 10px; padding: 10px 12px; margin: 10px 0; }
      summary { cursor: pointer; font-weight: 650; }
      ul { margin: 8px 0 0 18px; }
      li { margin: 6px 0; }
      a { color: inherit; }
    </style>
  </head>
  <body>
    <h2 style="margin:0;">cc-logger admin</h2>
    <p class="muted">Expand a user → project → session to open replay.</p>
    <div class="muted" id="status">Loading users…</div>
    <div id="tree"></div>
    <script>
      function esc(s){ return (s||"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;"); }
      const status = document.getElementById("status");
      const tree = document.getElementById("tree");

      async function getJson(url){
        const r = await fetch(url);
        if(!r.ok) throw new Error("HTTP " + r.status);
        return await r.json();
      }

      async function loadUsers(){
        const j = await getJson("/admin/api/users");
        const users = j.users || [];
        tree.innerHTML = "";
        for(const u of users){
          const d = document.createElement("details");
          d.innerHTML = `<summary><code>${esc(u)}</code></summary><div class="muted">Loading projects…</div>`;
          d.addEventListener("toggle", async () => {
            if(!d.open) return;
            const box = d.querySelector("div");
            box.textContent = "Loading projects…";
            try{
              const pj = await getJson("/admin/api/projects?user_id=" + encodeURIComponent(u));
              const projects = pj.projects || [];
              if(!projects.length){ box.textContent = "(no projects)"; return; }
              const ul = document.createElement("ul");
              for(const p of projects){
                const pd = document.createElement("details");
                pd.innerHTML = `<summary>${esc(p)}</summary><div class="muted">Loading sessions…</div>`;
                pd.addEventListener("toggle", async () => {
                  if(!pd.open) return;
                  const pbox = pd.querySelector("div");
                  pbox.textContent = "Loading sessions…";
                  try{
                    const sj = await getJson("/admin/api/sessions?user_id=" + encodeURIComponent(u) + "&project=" + encodeURIComponent(p));
                    const sessions = sj.sessions || [];
                    if(!sessions.length){ pbox.textContent="(no sessions)"; return; }
                    const sul = document.createElement("ul");
                    for(const s of sessions){
                      const li = document.createElement("li");
                      const href = "/admin/replay?user_id=" + encodeURIComponent(u) + "&project=" + encodeURIComponent(p) + "&session_id=" + encodeURIComponent(s.session_id);
                      const label = `${esc(s.session_id)}${s.has_transformed ? "" : " (raw only)"}`;
                      const ts = s.last_modified ? ` <span class="muted">${new Date(s.last_modified).toLocaleString()}</span>` : "";
                      li.innerHTML = `<a href="${href}"><code>${label}</code></a>${ts}`;
                      sul.appendChild(li);
                    }
                    pbox.innerHTML = "";
                    pbox.appendChild(sul);
                  }catch(e){
                    pbox.textContent = "Failed to load sessions: " + (e && e.message ? e.message : String(e));
                  }
                });
                const li = document.createElement("li");
                li.appendChild(pd);
                ul.appendChild(li);
              }
              box.innerHTML = "";
              box.appendChild(ul);
            }catch(e){
              box.textContent = "Failed to load projects: " + (e && e.message ? e.message : String(e));
            }
          });
          tree.appendChild(d);
        }
        status.textContent = "Loaded " + users.length + " users.";
      }

      loadUsers().catch(e => {
        status.textContent = "Failed to load users: " + (e && e.message ? e.message : String(e));
      });
    </script>
  </body>
</html>
"""
    return HTMLResponse(content=body, status_code=200)


@app.get("/admin/api/users")
def admin_list_users(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    admin_user = _require_admin_basic(authorization)
    bucket = _admin_s3_bucket()
    s3 = _admin_s3_client()
    cps = _s3_list_common_prefixes(s3=s3, bucket=bucket, prefix="")
    users = sorted({p.strip("/").split("/", 1)[0] for p in cps if isinstance(p, str) and p.strip("/")})
    _audit("admin_list_users", actor=admin_user, details={"count": len(users)})
    return {"bucket": bucket, "users": users}


@app.get("/admin/api/projects")
def admin_list_projects(
    authorization: Optional[str] = Header(default=None),
    user_id: str = "",
) -> dict[str, Any]:
    admin_user = _require_admin_basic(authorization)
    user_id = _admin_validate_user_id(user_id)
    bucket = _admin_s3_bucket()
    s3 = _admin_s3_client()

    base = f"{user_id}/claude-projects/"
    cps = _s3_list_common_prefixes(s3=s3, bucket=bucket, prefix=base)
    projects: list[str] = []
    for pfx in cps:
        if not isinstance(pfx, str) or not pfx.startswith(base):
            continue
        rest = pfx[len(base) :].strip("/")
        if rest:
            projects.append(rest)
    projects = sorted(set(projects))
    _audit("admin_list_projects", actor=admin_user, details={"user_id": user_id, "count": len(projects)})
    return {"bucket": bucket, "user_id": user_id, "projects": projects}


@app.get("/admin/api/sessions")
def admin_list_sessions(
    authorization: Optional[str] = Header(default=None),
    user_id: str = "",
    project: str = "",
) -> dict[str, Any]:
    admin_user = _require_admin_basic(authorization)
    user_id = _admin_validate_user_id(user_id)
    project = _admin_validate_project(project)
    bucket = _admin_s3_bucket()
    s3 = _admin_s3_client()

    base = f"{user_id}/claude-projects/{project}/"
    objs = _s3_list_keys(s3=s3, bucket=bucket, prefix=base, max_keys=5000)

    sessions: dict[str, dict[str, Any]] = {}
    for obj in objs:
        key = obj.get("Key")
        if not isinstance(key, str) or not key.startswith(base):
            continue
        rel = key[len(base) :]
        if not rel:
            continue

        # raw: <session-id>.jsonl
        if "/" not in rel and rel.endswith(".jsonl"):
            sid = rel.rsplit(".", 1)[0]
            if sid:
                lm = obj.get("LastModified")
                ts = lm.isoformat() if hasattr(lm, "isoformat") else str(lm) if lm else None
                sessions.setdefault(sid, {"session_id": sid, "has_transformed": False, "last_modified": ts})
            continue

        # transformed: <session-id>/transformed-logs/session.jsonl
        if rel.endswith("/transformed-logs/session.jsonl"):
            sid = rel.split("/", 1)[0]
            if sid:
                rec = sessions.setdefault(sid, {"session_id": sid, "has_transformed": False})
                rec["has_transformed"] = True
            continue

    out = sorted(sessions.values(), key=lambda r: r.get("session_id") or "")
    _audit("admin_list_sessions", actor=admin_user, details={"user_id": user_id, "project": project, "count": len(out)})
    return {"bucket": bucket, "user_id": user_id, "project": project, "sessions": out}


@app.get("/admin/replay", response_class=HTMLResponse)
def admin_replay_page(authorization: Optional[str] = Header(default=None)) -> HTMLResponse:
    admin_user = _require_admin_basic(authorization)
    _audit("admin_replay_page", actor=admin_user, details={})
    return HTMLResponse(content=render_replay_html(), status_code=200)


@app.get("/admin/api/replay/payload")
def admin_replay_payload(
    authorization: Optional[str] = Header(default=None),
    user_id: str = "",
    project: str = "",
    session_id: str = "",
) -> dict[str, Any]:
    admin_user = _require_admin_basic(authorization)
    user_id = _admin_validate_user_id(user_id)
    project = _admin_validate_project(project)
    session_id = _admin_validate_session_id(session_id)

    bucket = _admin_s3_bucket()
    s3 = _admin_s3_client()

    main_key = f"{user_id}/claude-projects/{project}/{session_id}/transformed-logs/session.jsonl"
    try:
        main_events = _parse_jsonl(_s3_read_text(s3=s3, bucket=bucket, key=main_key))
    except Exception:
        raise HTTPException(status_code=404, detail="transformed session not found")

    sub_prefix = f"{user_id}/claude-projects/{project}/{session_id}/transformed-logs/subagents/"
    sub_objs = _s3_list_keys(s3=s3, bucket=bucket, prefix=sub_prefix, max_keys=5000)
    sub_keys: list[str] = []
    for obj in sub_objs:
        k = obj.get("Key")
        if isinstance(k, str) and k.endswith("_session.jsonl"):
            sub_keys.append(k)
    sub_keys = sorted(set(sub_keys))

    subagents: dict[str, list[dict[str, Any]]] = {}
    for k in sub_keys:
        name = k.rsplit("/", 1)[-1]
        agent_id = name[: -len("_session.jsonl")] if name.endswith("_session.jsonl") else name
        try:
            subagents[agent_id] = _parse_jsonl(_s3_read_text(s3=s3, bucket=bucket, key=k))
        except Exception:
            subagents[agent_id] = [{"type": "error", "message": f"failed to load subagent: {k}"}]

    _audit(
        "admin_replay_payload",
        actor=admin_user,
        details={"user_id": user_id, "project": project, "session_id": session_id, "subagents": len(subagents)},
    )
    return {
        "bucket": bucket,
        "session_id": session_id,
        "main_key": main_key,
        "subagent_keys": sub_keys,
        "events": main_events,
        "subagents": subagents,
    }


@app.get("/cron/process")
@app.post("/cron/process")
def cron_process(request: Request, max_sessions: int = 25) -> dict[str, Any]:
    """
    Vercel Cron endpoint: process new/updated raw sessions in S3 and generate transformed logs.
    """
    _require_cron(request)
    if not _cron_try_acquire_lock(ttl_seconds=55):
        # Another invocation already ran recently; no-op.
        return {"ok": True, "locked": True, "processed": [], "skipped": 0, "truncated": False}
    # No user-supplied prefix scanning here; just bounded processing.
    out = process_s3_transforms(max_sessions=max_sessions)
    out["locked"] = False
    return out

