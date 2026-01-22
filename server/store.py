from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import redis  # type: ignore
except Exception:  # pragma: no cover
    redis = None


def _now() -> int:
    return int(time.time())


@dataclass(frozen=True)
class DeviceRow:
    device_code: str
    user_code: str
    expires_at: int
    status: str
    user_id: Optional[str]
    refresh_token_hash: Optional[str]


class Store:
    def create_device(self, *, device_code: str, user_code: str, expires_at: int) -> None: ...
    def get_by_device_code(self, device_code: str) -> Optional[DeviceRow]: ...
    def approve(self, *, user_code: str, user_id: str) -> bool: ...
    def mark_refresh_issued(self, *, device_code: str, user_id: str, refresh_token_hash: str) -> None: ...
    def user_id_for_refresh_hash(self, refresh_token_hash: str) -> Optional[str]: ...


class SQLiteStore(Store):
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

    def create_device(self, *, device_code: str, user_code: str, expires_at: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO device_codes(device_code, user_code, expires_at, status, user_id, refresh_token_hash) "
                "VALUES (?, ?, ?, 'pending', NULL, NULL)",
                (device_code, user_code, int(expires_at)),
            )

    def get_by_device_code(self, device_code: str) -> Optional[DeviceRow]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM device_codes WHERE device_code = ?", (device_code,)).fetchone()
        if not row:
            return None
        return DeviceRow(
            device_code=str(row["device_code"]),
            user_code=str(row["user_code"]),
            expires_at=int(row["expires_at"]),
            status=str(row["status"]),
            user_id=(str(row["user_id"]) if row["user_id"] is not None else None),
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

    def mark_refresh_issued(self, *, device_code: str, user_id: str, refresh_token_hash: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE device_codes SET status='consumed', refresh_token_hash=? WHERE device_code=?",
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


class RedisStore(Store):
    def __init__(self, redis_url: str) -> None:
        if redis is None:
            raise RuntimeError("redis dependency missing")
        self.r = redis.Redis.from_url(redis_url, decode_responses=True)

    def _device_key(self, device_code: str) -> str:
        return f"cc:device:{device_code}"

    def _user_code_key(self, user_code: str) -> str:
        return f"cc:usercode:{user_code}"

    def _refresh_key(self, refresh_hash: str) -> str:
        return f"cc:refresh:{refresh_hash}"

    def create_device(self, *, device_code: str, user_code: str, expires_at: int) -> None:
        ttl = max(1, int(expires_at) - _now())
        dk = self._device_key(device_code)
        uk = self._user_code_key(user_code)
        pipe = self.r.pipeline()
        pipe.hset(
            dk,
            mapping={
                "device_code": device_code,
                "user_code": user_code,
                "expires_at": str(int(expires_at)),
                "status": "pending",
                "user_id": "",
                "refresh_token_hash": "",
            },
        )
        pipe.set(uk, device_code)
        pipe.expire(dk, ttl)
        pipe.expire(uk, ttl)
        pipe.execute()

    def get_by_device_code(self, device_code: str) -> Optional[DeviceRow]:
        dk = self._device_key(device_code)
        data = self.r.hgetall(dk) or {}
        if not data:
            return None
        try:
            expires_at = int(data.get("expires_at") or "0")
        except Exception:
            expires_at = 0
        user_id = (data.get("user_id") or "").strip() or None
        rth = (data.get("refresh_token_hash") or "").strip() or None
        return DeviceRow(
            device_code=data.get("device_code") or device_code,
            user_code=data.get("user_code") or "",
            expires_at=expires_at,
            status=data.get("status") or "pending",
            user_id=user_id,
            refresh_token_hash=rth,
        )

    def approve(self, *, user_code: str, user_id: str) -> bool:
        uk = self._user_code_key(user_code)
        device_code = self.r.get(uk)
        if not device_code:
            return False
        dk = self._device_key(device_code)
        status = self.r.hget(dk, "status")
        if status != "pending":
            return False
        self.r.hset(dk, mapping={"status": "authorized", "user_id": user_id})
        return True

    def mark_refresh_issued(self, *, device_code: str, user_id: str, refresh_token_hash: str) -> None:
        dk = self._device_key(device_code)
        rk = self._refresh_key(refresh_token_hash)
        pipe = self.r.pipeline()
        pipe.hset(dk, mapping={"status": "consumed", "refresh_token_hash": refresh_token_hash, "user_id": user_id})
        pipe.set(rk, user_id)
        pipe.execute()

    def user_id_for_refresh_hash(self, refresh_token_hash: str) -> Optional[str]:
        uid = self.r.get(self._refresh_key(refresh_token_hash))
        return uid.strip() if isinstance(uid, str) and uid.strip() else None


def load_store(*, db_path: Path) -> Store:
    ru = os.environ.get("REDIS_URL") or os.environ.get("KV_REDIS_URL")
    if isinstance(ru, str) and ru.strip():
        return RedisStore(ru.strip())
    return SQLiteStore(db_path)

