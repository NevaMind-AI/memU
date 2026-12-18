"""Host-specific projections of raw record envelopes."""

from __future__ import annotations

import json
from typing import Any

from memu.app.memorize.dehydrate import (
    TranscriptTrack,
    _load_dict,
    compact_tool_arguments_string,
    compact_tool_content,
    project_content,
    strip_transport_noise,
    truncate_head_tail,
)


def project_message_envelope(clean: str, track: TranscriptTrack, *, body_key: str = "message") -> str | None:
    """Project a record carrying ``entry[body_key]["content"]`` (plus optional tool output)."""
    entry = _load_dict(clean)
    body = entry.get(body_key) if (entry is not None and body_key) else entry
    if entry is None or not isinstance(body, dict):
        return clean

    role = body.get("role")
    if track == "memory" and role in ("toolResult", "bashExecution", "tool"):
        return None

    changed = False
    if role == "toolResult" and "content" in body:
        body["content"], changed = compact_tool_content(body["content"])
    elif role == "bashExecution" and isinstance(body.get("output"), str):
        body["output"], changed = truncate_head_tail(body["output"])
    elif "content" in body:
        projected, changed = project_content(body["content"], track)
        if projected is None:
            return None
        if changed:
            body["content"] = projected

    return json.dumps(entry, ensure_ascii=False) if changed else clean


def _project_function_call_family(
    clean: str,
    track: TranscriptTrack,
    *,
    body_key: str | None,
    result_type: str,
) -> str | None:
    entry = _load_dict(clean)
    body = entry.get(body_key) if (entry is not None and body_key) else entry
    if entry is None or not isinstance(body, dict):
        return clean

    typ = body.get("type")
    if track == "memory" and typ in ("function_call", result_type):
        return None

    changed = False
    if typ == "message" and "content" in body:
        projected, changed = project_content(body["content"], track)
        if projected is None:
            return None
        if changed:
            body["content"] = projected
    elif typ == "function_call" and isinstance(body.get("arguments"), str):
        body["arguments"], changed = compact_tool_arguments_string(body["arguments"])
    elif typ == result_type and "output" in body:
        body["output"], changed = compact_tool_content(body["output"])

    return json.dumps(entry, ensure_ascii=False) if changed else clean


def project_codex_record(clean: str, track: TranscriptTrack) -> str | None:
    """Project a Codex ``response_item`` record onto ``memory`` or ``skill``."""
    return _project_function_call_family(clean, track, body_key="payload", result_type="function_call_output")


def project_workbuddy_record(clean: str, track: TranscriptTrack) -> str | None:
    """Project a WorkBuddy message/function_call record onto ``memory`` or ``skill``."""
    return _project_function_call_family(clean, track, body_key=None, result_type="function_call_result")


def _project_hermes_content(entry: dict[str, Any], role: Any) -> bool:
    content = entry.get("content")
    if not isinstance(content, str):
        return False
    if role == "tool":
        trimmed, changed = truncate_head_tail(content)
        if changed:
            entry["content"] = trimmed
        return changed
    cleaned = strip_transport_noise(content)
    if cleaned == content:
        return False
    if cleaned.strip():
        entry["content"] = cleaned
    else:
        del entry["content"]
    return True


def project_hermes_record(clean: str, track: TranscriptTrack) -> str | None:
    """Project a Hermes SQLite row JSON record onto ``memory`` or ``skill``."""
    entry = _load_dict(clean)
    if entry is None:
        return clean

    role = entry.get("role")
    if track == "memory" and role == "tool":
        return None

    changed = False
    if track == "memory" and "tool_calls" in entry:
        del entry["tool_calls"]
        changed = True
    elif track == "skill" and isinstance(entry.get("tool_calls"), str):
        entry["tool_calls"], changed = compact_tool_arguments_string(entry["tool_calls"])

    changed |= _project_hermes_content(entry, role)
    has_content = bool(str(entry.get("content") or "").strip())
    if not has_content and (track == "memory" or not entry.get("tool_calls")):
        return None

    return json.dumps(entry, ensure_ascii=False) if changed else clean
