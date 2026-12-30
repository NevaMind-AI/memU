"""Track-aware transcript dehydration helpers for memory and skill extraction.

Keeps runtime sanitization (``TranscriptSource.sanitize``) intact while letting
each host project kept records differently for the two bridging tracks:

* ``memory`` track (``<idx>.jsonl``): conversational prose only — strips binary
  media payloads, ``thinking``/reasoning traces, embedded ``toolCall``/``tool_use``
  blocks, and host transport wrapper tags (e.g. ``<task-notification>``).
* ``skill`` track (``<idx>_full.jsonl``): conversational prose plus bounded
  tool calls/outputs — strips ``thinking`` traces and base64/binary media while
  head+tail truncating oversized tool inputs and results so single tool logs
  cannot blow past CLI tool or context budgets.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, Literal

TranscriptTrack = Literal["memory", "skill"]

TOOL_OUTPUT_LIMIT = 1600
TOOL_OUTPUT_HEAD = 800
TOOL_OUTPUT_TAIL = 600
TOOL_ARG_FIELD_LIMIT = 600
TOOL_ARG_JSON_LIMIT = 1000
_INLINE_OMIT_MIN_DATA_CHARS = 128
_ANCHOR_ARG_KEYS = frozenset({
    "call_id",
    "cmd",
    "command",
    "file",
    "file_path",
    "filename",
    "filepath",
    "path",
    "pattern",
    "query",
    "session_id",
    "target_file",
    "uri",
    "url",
})

_TRANSPORT_WRAPPER_RE = re.compile(
    r"<(task-notification|system-reminder|system_reminder|hook_prompt|attached_files|environment_details|additional_data)\b[^>]*>.*?</\1>",
    re.DOTALL,
)
_USER_QUERY_TAG_RE = re.compile(r"</?user_query\b[^>]*>")

_BINARY_BLOCK_TYPES = frozenset({"image", "input_image", "audio", "input_audio", "video"})
_THINKING_BLOCK_TYPES = frozenset({"thinking", "redacted_thinking", "reasoning"})
_TEXT_BLOCK_TYPES = frozenset({"text", "input_text", "output_text"})
_TOOL_USE_BLOCK_TYPES = frozenset({"toolCall", "tool_use", "server_tool_use", "mcp_tool_use"})
_TOOL_RESULT_BLOCK_TYPES = frozenset({"toolResult", "tool_result", "mcp_tool_result"})


def _load_dict(raw: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def strip_transport_noise(text: str) -> str:
    """Remove host transport wrapper tags while keeping surrounding user prose."""
    if "<" not in text:
        return text
    cleaned = _TRANSPORT_WRAPPER_RE.sub("", text)
    cleaned = _USER_QUERY_TAG_RE.sub("", cleaned)
    return cleaned.strip() if cleaned != text else text


def truncate_head_tail(
    text: str,
    *,
    limit: int = TOOL_OUTPUT_LIMIT,
    head: int = TOOL_OUTPUT_HEAD,
    tail: int = TOOL_OUTPUT_TAIL,
) -> tuple[str, bool]:
    """Return bounded text preserving both start and end (errors live at the tail)."""
    if len(text) <= limit:
        return text, False
    omitted = len(text) - head - tail
    if omitted <= 0:
        return text, False
    prefix = text[:head].rstrip()
    suffix = text[-tail:].lstrip() if tail > 0 else ""
    marker = f"\n... [truncated {omitted} chars] ...\n"
    return (f"{prefix}{marker}{suffix}" if suffix else f"{prefix}\n... [truncated {omitted} chars]"), True


def _binary_placeholder(block: dict[str, Any]) -> dict[str, Any]:
    mime = block.get("mimeType") or block.get("media_type")
    source = block.get("source")
    if isinstance(source, dict) and not mime:
        mime = source.get("media_type")
    out: dict[str, Any] = {"type": block.get("type", "image"), "omitted": "binary media omitted"}
    if isinstance(mime, str) and mime:
        out["mimeType"] = mime
    return out


def _is_binary_media_block(block: dict[str, Any]) -> bool:
    if block.get("type") not in _BINARY_BLOCK_TYPES:
        return False
    if isinstance(block.get("data"), str) and len(block["data"]) >= _INLINE_OMIT_MIN_DATA_CHARS:
        return True
    source = block.get("source")
    if (
        isinstance(source, dict)
        and isinstance(source.get("data"), str)
        and len(source["data"]) >= _INLINE_OMIT_MIN_DATA_CHARS
    ):
        return True
    url = block.get("image_url")
    if isinstance(url, str) and url.startswith("data:") and len(url) >= _INLINE_OMIT_MIN_DATA_CHARS:
        return True
    return (
        isinstance(url, dict)
        and isinstance(url.get("url"), str)
        and url["url"].startswith("data:")
        and len(url["url"]) >= _INLINE_OMIT_MIN_DATA_CHARS
    )


def _compact_arg_string_value(value: str, field_limit: int) -> tuple[str, bool]:
    if field_limit <= 0:
        if len(value) > 40:
            return f"[truncated {len(value)} chars]", True
        return value, False
    head = min(400, max(1, (field_limit * 2) // 3))
    tail = min(150, max(0, field_limit - head - 25))
    return truncate_head_tail(value, limit=field_limit, head=head, tail=tail)


def compact_tool_mapping(
    mapping: Any,
    *,
    field_limit: int = TOOL_ARG_FIELD_LIMIT,
    preserve_anchors: bool = True,
) -> tuple[Any, bool]:
    """Compact oversized string values inside tool arguments/inputs (preserving paths & keys)."""
    if isinstance(mapping, str):
        return truncate_head_tail(mapping, limit=TOOL_ARG_JSON_LIMIT, head=600, tail=250)
    if not isinstance(mapping, dict):
        return mapping, False
    changed = False
    out: dict[str, Any] = {}
    for key, value in mapping.items():
        effective_limit = TOOL_ARG_FIELD_LIMIT if (preserve_anchors and key in _ANCHOR_ARG_KEYS) else field_limit
        trimmed: Any
        if isinstance(value, str):
            trimmed, did_trim = _compact_arg_string_value(value, effective_limit)
        elif isinstance(value, dict):
            trimmed, did_trim = compact_tool_mapping(
                value, field_limit=effective_limit, preserve_anchors=preserve_anchors
            )
        elif isinstance(value, list):
            trimmed, did_trim = _compact_json_list(
                value, field_limit=effective_limit, preserve_anchors=preserve_anchors
            )
        else:
            trimmed, did_trim = value, False
        out[key] = trimmed
        changed |= did_trim
    return (out if changed else mapping), changed


def _compact_json_list(
    values: list[Any],
    *,
    field_limit: int,
    preserve_anchors: bool = True,
) -> tuple[list[Any], bool]:
    changed = False
    out: list[Any] = []
    for item in values:
        trimmed: Any
        if isinstance(item, str):
            trimmed, did_trim = _compact_arg_string_value(item, field_limit)
        elif isinstance(item, dict):
            trimmed, did_trim = compact_tool_mapping(item, field_limit=field_limit, preserve_anchors=preserve_anchors)
        else:
            trimmed, did_trim = item, False
        out.append(trimmed)
        changed |= did_trim
    return (out if changed else values), changed


def compact_tool_content(value: Any) -> tuple[Any, bool]:
    """Bound oversized tool output strings or block lists while omitting inline binary media."""
    if isinstance(value, str):
        return truncate_head_tail(value)
    if isinstance(value, dict):
        if _is_binary_media_block(value):
            return _binary_placeholder(value), True
        if value.get("type") in _TEXT_BLOCK_TYPES and isinstance(value.get("text"), str):
            trimmed, did_trim = truncate_head_tail(value["text"])
            if did_trim:
                return {**value, "text": trimmed}, True
        return value, False
    if not isinstance(value, list):
        return value, False
    changed = False
    out: list[Any] = []
    for item in value:
        compacted, item_changed = compact_tool_content(item)
        out.append(compacted)
        changed |= item_changed
    return (out if changed else value), changed


def _compact_parsed_args(parsed: Any) -> str | None:
    if not isinstance(parsed, (dict, list)):
        return None
    last_dict: dict[str, Any] | None = None
    for limit in (TOOL_ARG_FIELD_LIMIT, 200, 80, 0):
        compacted, _ = compact_tool_mapping(parsed, field_limit=limit, preserve_anchors=True)
        if isinstance(compacted, (dict, list)):
            serialized = json.dumps(compacted, ensure_ascii=False)
            if len(serialized) <= TOOL_ARG_JSON_LIMIT:
                return serialized
            if isinstance(compacted, dict):
                last_dict = compacted
    if last_dict is not None:
        anchored = {k: v for k, v in last_dict.items() if k in _ANCHOR_ARG_KEYS}
        if anchored:
            anchored["_truncated"] = True
            serialized = json.dumps(anchored, ensure_ascii=False)
            if len(serialized) <= TOOL_ARG_JSON_LIMIT:
                return serialized
    return None


def compact_tool_arguments_string(raw: str) -> tuple[str, bool]:
    """Compact oversized JSON-encoded tool arguments while keeping valid JSON and anchors."""
    if len(raw) <= TOOL_ARG_JSON_LIMIT:
        return raw, False
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return truncate_head_tail(raw, limit=TOOL_ARG_JSON_LIMIT, head=600, tail=250)
    if (serialized := _compact_parsed_args(parsed)) is not None:
        return serialized, serialized != raw
    return truncate_head_tail(raw, limit=TOOL_ARG_JSON_LIMIT, head=600, tail=250)


def _compact_tool_use_block(block: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    out = dict(block)
    changed = False
    for key in ("arguments", "input"):
        if key not in out:
            continue
        val = out[key]
        compacted, did_trim = compact_tool_arguments_string(val) if isinstance(val, str) else compact_tool_mapping(val)
        if did_trim:
            out[key] = compacted
            changed = True
    return (out if changed else block), changed


def _project_skill_block(block: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    btype = block.get("type")
    if btype in _THINKING_BLOCK_TYPES:
        return None, True
    if _is_binary_media_block(block):
        return _binary_placeholder(block), True
    if btype in _TEXT_BLOCK_TYPES and isinstance(block.get("text"), str):
        cleaned = strip_transport_noise(block["text"])
        if cleaned != block["text"]:
            return ({**block, "text": cleaned} if cleaned else None), True
        return block, False
    if btype in _TOOL_USE_BLOCK_TYPES:
        return _compact_tool_use_block(block)
    if btype in _TOOL_RESULT_BLOCK_TYPES and "content" in block:
        compacted, did_trim = compact_tool_content(block["content"])
        if did_trim:
            return {**block, "content": compacted}, True
    return block, False


def _project_memory_block(block: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    btype = block.get("type")
    if btype in _THINKING_BLOCK_TYPES | _TOOL_USE_BLOCK_TYPES | _TOOL_RESULT_BLOCK_TYPES:
        return None, True
    if btype in _BINARY_BLOCK_TYPES or _is_binary_media_block(block):
        return None, True
    if btype in _TEXT_BLOCK_TYPES and isinstance(block.get("text"), str):
        cleaned = strip_transport_noise(block["text"])
        if not cleaned.strip():
            return None, True
        return ({**block, "text": cleaned}, True) if cleaned != block["text"] else (block, False)
    return block, False


def _has_memory_text(block: Any) -> bool:
    return (
        isinstance(block, dict) and block.get("type") in _TEXT_BLOCK_TYPES and bool(str(block.get("text", "")).strip())
    )


def project_content(content: Any, track: TranscriptTrack) -> tuple[Any, bool]:
    """Project a message ``content`` field (string or list of blocks) for ``track``."""
    if isinstance(content, str):
        cleaned = strip_transport_noise(content)
        if not cleaned.strip():
            return None, True
        return cleaned, cleaned != content
    if not isinstance(content, list):
        return content, False

    changed = False
    kept: list[Any] = []
    projector = _project_memory_block if track == "memory" else _project_skill_block
    for block in content:
        if not isinstance(block, dict):
            kept.append(block)
            continue
        projected, item_changed = projector(block)
        changed |= item_changed
        if projected is not None:
            kept.append(projected)

    if not kept or (track == "memory" and not any(_has_memory_text(b) for b in kept)):
        return None, True
    return (kept if changed else content), changed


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


def _compact_hermes_call(call: dict[str, Any], limit: int) -> dict[str, Any]:
    """Compact the arguments inside a call, preserving their original encoding."""
    function = call.get("function", call)
    raw = function.get("arguments") if isinstance(function, dict) else None
    args = _load_dict(raw) if isinstance(raw, str) else raw
    if not isinstance(args, dict):
        trimmed: dict[str, Any] = compact_tool_mapping(call, field_limit=limit)[0]
        return trimmed
    compacted, _ = compact_tool_mapping(args, field_limit=limit)
    if limit == 0:
        anchors = {k: v for k, v in compacted.items() if k in _ANCHOR_ARG_KEYS}
        if anchors and len(anchors) < len(compacted):
            compacted = {**anchors, "_truncated": True}
    if isinstance(raw, str):
        compacted = json.dumps(compacted, ensure_ascii=False, separators=(",", ":"))
    updated = {**function, "arguments": compacted}
    return updated if function is call else {**call, "function": updated}


def _compact_hermes_calls(raw: str) -> tuple[str, bool]:
    """Keep complete calls within the skill budget, shrinking payloads before dropping calls."""
    if len(raw) <= TOOL_ARG_JSON_LIMIT:
        return raw, False
    try:
        calls = json.loads(raw)
    except json.JSONDecodeError:
        return compact_tool_arguments_string(raw)
    if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
        return compact_tool_arguments_string(raw)

    for limit in (TOOL_ARG_FIELD_LIMIT, 200, 80, 0):
        kept: list[str] = []
        size = 2  # Array brackets.
        for call in calls:
            encoded = json.dumps(_compact_hermes_call(call, limit), ensure_ascii=False, separators=(",", ":"))
            size += len(encoded) + (1 if kept else 0)
            if size > TOOL_ARG_JSON_LIMIT:
                break
            kept.append(encoded)
        else:
            return "[" + ",".join(kept) + "]", True

    while True:
        marker = json.dumps({"_truncated": len(calls) - len(kept)})
        encoded = "[" + ",".join([*kept, marker]) + "]"
        if len(encoded) <= TOOL_ARG_JSON_LIMIT:
            return encoded, True
        kept.pop()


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
        entry["tool_calls"], changed = _compact_hermes_calls(entry["tool_calls"])

    changed |= _project_hermes_content(entry, role)
    has_content = bool(str(entry.get("content") or "").strip())
    if not has_content and (track == "memory" or not entry.get("tool_calls")):
        return None

    return json.dumps(entry, ensure_ascii=False) if changed else clean


def is_user_message_record(record: str) -> bool:
    """Return True if a JSON record carries ``role == 'user'`` at known nesting positions."""
    entry = _load_dict(record)
    if entry is None:
        return False
    if entry.get("role") == "user":
        return True
    for nested_key in ("message", "payload"):
        nested = entry.get(nested_key)
        if isinstance(nested, dict) and nested.get("role") == "user":
            return True
    return False


def extract_record_cwd(record: str) -> str | None:
    """Extract workspace ``cwd`` metadata from a raw or projected record when present."""
    entry = _load_dict(record)
    if entry is None:
        return None
    for candidate in (entry, entry.get("payload"), entry.get("message")):
        if isinstance(candidate, dict):
            cwd = candidate.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                return cwd.strip()
    return None


def build_prior_context_boundary(
    prior_lines: Sequence[str],
    *,
    compaction_summary: str | None = None,
    max_bytes: int = 3072,
) -> str | None:
    """Build one read-only prologue marker for mid-session or post-compaction continuation."""
    summary_text = compaction_summary.strip() if isinstance(compaction_summary, str) else ""
    if summary_text:
        summary_text, _ = truncate_head_tail(summary_text, limit=1200, head=700, tail=400)

    selected_turns: list[Any] = []
    remaining = max_bytes - (len(summary_text.encode("utf-8")) if summary_text else 0)
    for raw in reversed(list(prior_lines)):
        trimmed_raw = raw.strip()
        if not trimmed_raw:
            continue
        cost = len(trimmed_raw.encode("utf-8"))
        if selected_turns and cost > remaining:
            break
        if not selected_turns and cost > remaining and remaining > 256:
            trimmed_raw, _ = truncate_head_tail(trimmed_raw, limit=remaining, head=remaining // 2, tail=remaining // 3)
        parsed = _load_dict(trimmed_raw)
        selected_turns.append(parsed if parsed is not None else trimmed_raw)
        remaining -= cost
        if len(selected_turns) >= 3 or remaining <= 0:
            break
    selected_turns.reverse()

    if not summary_text and not selected_turns:
        return None

    payload: dict[str, Any] = {
        "memu_boundary": "prior_context_readonly",
        "note": (
            "Read-only background context from earlier in this session. "
            "Do NOT extract memories, skills, or resources from this prologue; "
            "only mine the new turns below."
        ),
    }
    if summary_text:
        payload["compaction_summary"] = summary_text
    if selected_turns:
        payload["recent_turns"] = selected_turns
    return json.dumps(payload, ensure_ascii=False)


def build_session_boundary(
    *,
    boundary: Literal["session_start", "window_start"],
    key: str,
    session_id: str,
    segment: str | None = None,
    part: str | None = None,
    lines: str | None = None,
    timestamp: str | None = None,
    cwd: str | None = None,
) -> str:
    """Build one legal JSONL delimiter marking a coalesced session or split window."""
    payload: dict[str, Any] = {
        "memu_boundary": boundary,
        "session_id": session_id,
        "key": key,
    }
    if segment:
        payload["segment"] = segment
    if part:
        payload["part"] = part
    if lines:
        payload["lines"] = lines
    if timestamp:
        payload["timestamp"] = timestamp
    if cwd:
        payload["cwd"] = cwd
    return json.dumps(payload, ensure_ascii=False)
