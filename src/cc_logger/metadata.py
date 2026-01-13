from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
from pathlib import Path
from typing import Any, Optional


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        return datetime.fromisoformat(ts)
    except Exception:
        return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class SessionMetadata:

    session_id: str
    extracted_at: str
    source_claude_jsonl_path: str

    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_seconds: Optional[float] = None

    user_turns: int = 0

    tool_calls_total: int = 0
    tool_calls_by_name: dict[str, int] = field(default_factory=dict)


_LOCAL_COMMAND_MARKER_RE = re.compile(
    r"<(command-name|command-message|command-args|local-command-stdout|local-command-stderr|local-command-caveat)>"
)

_INTERRUPT_MARKER_RE = re.compile(r"\[Request interrupted by user for tool use\]", re.IGNORECASE)


def derive_metadata_from_events(
    session_id: str, source_path: Path, events: list[dict[str, Any]]
) -> SessionMetadata:
    md = SessionMetadata(
        session_id=session_id,
        extracted_at=_utc_now_iso(),
        source_claude_jsonl_path=str(source_path),
    )

    if events:
        start_ts = next(
            (e.get("timestamp") for e in events if isinstance(e.get("timestamp"), str)), None
        )
        end_ts = next(
            (e.get("timestamp") for e in reversed(events) if isinstance(e.get("timestamp"), str)),
            None,
        )
        md.started_at = start_ts
        md.ended_at = end_ts
        if isinstance(start_ts, str) and isinstance(end_ts, str):
            a = _parse_iso(start_ts)
            b = _parse_iso(end_ts)
            if a and b:
                md.duration_seconds = max(0.0, (b - a).total_seconds())

    tool_counts: Counter[str] = Counter()

    for e in events:
        et = e.get("type")

        if et == "assistant":
            msg = e.get("message") or {}
            if isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, list):
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            name = block.get("name")
                            if isinstance(name, str) and name:
                                tool_counts[name] += 1

        if et == "user":
            # Claude Code injects additional "user" events for local-command wrappers.
            # These should never count as user turns.
            if e.get("isMeta") is True:
                continue

            msg = e.get("message") or {}
            if isinstance(msg, dict) and msg.get("role") == "user":
                content = msg.get("content")
                if isinstance(content, str):
                    # Don't count local-command / command markup as a user "turn"
                    if _LOCAL_COMMAND_MARKER_RE.search(content) is None:
                        md.user_turns += 1
                elif isinstance(content, list):
                    # Content lists are usually tool_result wrappers; don't count those.
                    if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in content):
                        continue

                    # Claude/UIs sometimes emit a synthetic user event like:
                    # [{"type":"text","text":"[Request interrupted by user for tool use]"}]
                    # This should never count as a user turn.
                    if all(
                        isinstance(x, dict)
                        and x.get("type") == "text"
                        and isinstance(x.get("text"), str)
                        and _INTERRUPT_MARKER_RE.search(x.get("text") or "")
                        for x in content
                    ):
                        continue

                    md.user_turns += 1

    md.tool_calls_by_name = dict(tool_counts)
    md.tool_calls_total = sum(tool_counts.values())
    return md


def write_metadata(path: Path, md: SessionMetadata) -> None:
    path.write_text(json.dumps(md.__dict__, indent=2, sort_keys=True) + "\n", encoding="utf-8")

