from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional


_LOCAL_COMMAND_MARKER_RE = re.compile(
    r"<(command-name|command-message|command-args|local-command-stdout|local-command-stderr|local-command-caveat)>"
)


def _write_jsonl(path: Path, items: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for obj in items:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _flatten_text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for b in content:
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if bt == "text" and isinstance(b.get("text"), str):
            parts.append(b["text"])
        elif bt == "thinking" and isinstance(b.get("thinking"), str):
            parts.append(b["thinking"])
    return "\n".join([p for p in parts if p.strip()])


def normalize_claude_events_to_session_jsonl(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Convert Claude's raw ~/.claude/projects/<...>/<session-id>.jsonl into a compact,
    readable session.jsonl that contains ONLY:
    - user prompts (full text)
    - assistant responses (text + thinking)
    - tool calls
    - tool results (+ Bash execution trace fields)
    """
    out: list[dict[str, Any]] = []
    tool_use_by_id: dict[str, dict[str, Any]] = {}

    for e in events:
        et = e.get("type")
        ts = e.get("timestamp") if isinstance(e.get("timestamp"), str) else None
        cwd = e.get("cwd") if isinstance(e.get("cwd"), str) else None

        raw_uuid = e.get("uuid") if isinstance(e.get("uuid"), str) else None
        raw_parent_uuid = e.get("parentUuid") if isinstance(e.get("parentUuid"), str) else None
        raw_meta: dict[str, Any] = {"raw_type": et, "raw_uuid": raw_uuid, "raw_parent_uuid": raw_parent_uuid}

        if et == "user":
            # Skip Claude Code's injected wrapper events entirely.
            if e.get("isMeta") is True:
                continue

            msg = e.get("message")
            if not isinstance(msg, dict) or msg.get("role") != "user":
                continue

            content = msg.get("content")
            if isinstance(content, str):
                # Ignore local-command markup (/exit, caveat, stdout/stderr wrappers).
                if _LOCAL_COMMAND_MARKER_RE.search(content):
                    continue
                out.append({**raw_meta, "ts": ts, "cwd": cwd, "type": "user_prompt", "text": content})
                continue

            # Tool results are encoded as user messages with content blocks.
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") != "text" or not isinstance(block.get("text"), str):
                        continue
                    txt = block["text"]
                    # Preserve Claude Code interruption markers.
                    if "[Request interrupted by user for tool use]" in txt:
                        out.append({**raw_meta, "ts": ts, "cwd": cwd, "type": "user_interrupt", "text": txt})
                        continue
                    if txt.strip():
                        out.append({**raw_meta, "ts": ts, "cwd": cwd, "type": "user_prompt", "text": txt})

                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    tool_use_id = block.get("tool_use_id") if isinstance(block.get("tool_use_id"), str) else None
                    is_error = block.get("is_error") if isinstance(block.get("is_error"), bool) else False
                    tr_content = block.get("content")
                    tr_text = tr_content if isinstance(tr_content, str) else _flatten_text_blocks(tr_content)

                    tool_info = tool_use_by_id.get(tool_use_id or "", {})
                    tool_name = tool_info.get("name") if isinstance(tool_info.get("name"), str) else None
                    tool_input = tool_info.get("input") if isinstance(tool_info.get("input"), dict) else None
                    tool_cwd = tool_info.get("cwd") if isinstance(tool_info.get("cwd"), str) else cwd

                    raw_tool_use_result = e.get("toolUseResult")

                    record: dict[str, Any] = {
                        **raw_meta,
                        "ts": ts,
                        "cwd": tool_cwd,
                        "type": "tool_result",
                        "tool_use_id": tool_use_id,
                        "tool_name": tool_name,
                        "is_error": is_error,
                        "content": tr_text,
                        "result": raw_tool_use_result,
                    }
                    # Helpful for execution traces: include command for Bash.
                    if tool_name == "Bash" and tool_input and isinstance(tool_input.get("command"), str):
                        record["command"] = tool_input.get("command")
                    out.append(record)
            continue

        if et == "system":
            subtype = e.get("subtype") if isinstance(e.get("subtype"), str) else None
            duration_ms = e.get("durationMs") if isinstance(e.get("durationMs"), int) else None
            extra: dict[str, Any] = {}
            if subtype:
                extra["subtype"] = subtype
            if duration_ms is not None:
                extra["durationMs"] = duration_ms
            out.append({**raw_meta, "ts": ts, "cwd": cwd, "type": "system_message", **extra})
            continue

        if et == "assistant":
            msg = e.get("message")
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue

            model = msg.get("model") if isinstance(msg.get("model"), str) else None
            stop_reason = msg.get("stop_reason") if isinstance(msg.get("stop_reason"), str) else None
            llm_meta: dict[str, Any] = {}
            if model:
                llm_meta["model"] = model
            if stop_reason:
                llm_meta["stop_reason"] = stop_reason

            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and isinstance(block.get("text"), str):
                        out.append(
                            {**raw_meta, **llm_meta, "ts": ts, "cwd": cwd, "type": "assistant_text", "text": block["text"]}
                        )
                    elif bt == "thinking" and isinstance(block.get("thinking"), str):
                        out.append(
                            {
                                **raw_meta,
                                **llm_meta,
                                "ts": ts,
                                "cwd": cwd,
                                "type": "assistant_thinking",
                                "text": block["thinking"],
                            }
                        )
                    elif bt == "tool_use":
                        tool_use_id = block.get("id") if isinstance(block.get("id"), str) else None
                        name = block.get("name") if isinstance(block.get("name"), str) else None
                        tool_input = block.get("input") if isinstance(block.get("input"), dict) else None
                        if tool_use_id and name:
                            tool_use_by_id[tool_use_id] = {"name": name, "input": tool_input or {}, "cwd": cwd}
                        out.append(
                            {
                                **raw_meta,
                                **llm_meta,
                                "ts": ts,
                                "cwd": cwd,
                                "type": "tool_call",
                                "tool_use_id": tool_use_id,
                                "tool_name": name,
                                "input": tool_input,
                            }
                        )
            else:
                raise ValueError(
                    "Unexpected assistant message.content format; expected a list of blocks. "
                    f"got={type(content).__name__} ts={ts} uuid={e.get('uuid')}"
                )

            continue

    return out


def write_session_jsonl(*, claude_events: list[dict[str, Any]], dst: Path) -> None:
    normalized = normalize_claude_events_to_session_jsonl(claude_events)
    _write_jsonl(dst, normalized)

