from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Optional

try:
    import keyring  # type: ignore
except Exception:  # pragma: no cover
    keyring = None


def _config_path() -> Path:
    return Path.home() / ".config" / "cclogger" / "config.yaml"


def _load_config() -> dict[str, Any]:
    p = _config_path()
    if not p.exists():
        return {}
    try:
        out: dict[str, Any] = {}
        for ln in p.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#") or ":" not in ln:
                continue
            k, v = ln.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
        return out
    except Exception:
        return {}


def _save_config(cfg: dict[str, Any]) -> None:
    p = _config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for k in sorted(cfg.keys()):
        v = cfg[k]
        if v is None:
            continue
        s = str(v).replace("\n", " ")
        lines.append(f"{k}: {s}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass


def _api_base_url(cfg: dict[str, Any]) -> str:
    v = os.environ.get("CC_LOGGER_API_BASE_URL") or cfg.get("api_base_url") or "https://cc-loggerv2.vercel.app/"
    return str(v).rstrip("/")


def _http_json(method: str, url: str, payload: Optional[dict[str, Any]] = None, headers: Optional[dict[str, str]] = None) -> Any:
    body = None
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method=method.upper(), headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
            return json.loads(data.decode("utf-8", errors="replace")) if data else {}
    except urllib.error.URLError as e:
        raise RuntimeError(f"URL error calling {url}: {e}") from e
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if hasattr(e, "read") else ""
        raise RuntimeError(f"HTTP {e.code} {e.reason}: {raw}") from e


def _store_refresh_token(*, refresh_token: str) -> None:
    if keyring is not None:
        try:
            keyring.set_password("cc-logger", "refresh_token", refresh_token)
            return
        except Exception:
            pass
    # Fallback: store in config.yaml (0600 perms)
    cfg = _load_config()
    cfg["refresh_token"] = refresh_token
    _save_config(cfg)


def _load_refresh_token() -> Optional[str]:
    if keyring is not None:
        try:
            v = keyring.get_password("cc-logger", "refresh_token")
            if isinstance(v, str) and v.strip():
                return v.strip()
        except Exception:
            pass
    cfg = _load_config()
    v = cfg.get("refresh_token")
    return v.strip() if isinstance(v, str) and v.strip() else None


def _auth_login(argv: list[str]) -> int:
    cfg = _load_config()
    base = _api_base_url(cfg)

    start = _http_json("POST", f"{base}/device/start")
    device_code = start.get("device_code")
    user_code = start.get("user_code")
    verification_url = start.get("verification_url")
    expires_in = int(start.get("expires_in") or 600)
    interval = int(start.get("interval") or 2)
    if not isinstance(device_code, str) or not isinstance(user_code, str) or not isinstance(verification_url, str):
        print("ERROR: unexpected /device/start response", file=sys.stderr)
        return 2

    print("Open this URL and approve the device:")
    print(f"- user_code: {user_code}")
    print(f"- url: {verification_url}?user_code={user_code}")
    try:
        webbrowser.open(f"{verification_url}?user_code={user_code}", new=2)
    except Exception:
        pass

    deadline = time.time() + expires_in
    while time.time() < deadline:
        try:
            resp = _http_json("POST", f"{base}/device/poll", {"device_code": device_code})
            refresh_token = resp.get("refresh_token")
            user_id = resp.get("user_id")
            if isinstance(refresh_token, str) and isinstance(user_id, str):
                cfg["api_base_url"] = base
                cfg["user_id"] = user_id
                _save_config(cfg)
                _store_refresh_token(refresh_token=refresh_token)
                print("Logged in.")
                print(f"- saved: {_config_path()}")
                return 0
        except RuntimeError as e:
            # pending is encoded as HTTP 428 from server
            if "HTTP 428" in str(e):
                time.sleep(interval)
                continue
            if "HTTP 409" in str(e):
                print("ERROR: device code already consumed. Re-run: cc-logger auth", file=sys.stderr)
                return 2
            if "HTTP 410" in str(e):
                print("ERROR: device code expired", file=sys.stderr)
                return 2
            time.sleep(interval)
            continue

    print("ERROR: timed out waiting for approval", file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="cc-logger auth", add_help=True)
    p.parse_args(argv)
    return _auth_login([])

