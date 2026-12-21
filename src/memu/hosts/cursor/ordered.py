"""Read the active Cursor conversation in submission order."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Never, TypeVar

from memu.hosts.base import TranscriptReadError
from memu.hosts.cursor.turns import prompt_digest

_DIGEST = re.compile(r"[0-9a-f]{64}")
_Field = TypeVar("_Field", bytes, int)


class _InvalidConversation(ValueError):
    """The local store is incomplete or uses a different format."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"Cursor conversation: {detail}")


class _MissingManifest(_InvalidConversation):
    """The SQLite file does not identify a Cursor conversation."""


class _UnsupportedConversation(_InvalidConversation):
    """This store does not expose the fields required for native ordering."""


def _missing_manifest(detail: str) -> Never:
    raise _MissingManifest(detail)


def _unsupported(detail: str) -> Never:
    raise _UnsupportedConversation(detail)


def _invalid(detail: str) -> Never:
    raise _InvalidConversation(detail)


@dataclass(frozen=True)
class OrderedTurn:
    generation: str
    submitted_ms: int
    prompt: str
    output: tuple[dict[str, Any], ...]
    saved_reply_digest: str | None = None
    recovered_from_history: bool = False


@dataclass(frozen=True)
class _StoredTurn:
    generation: str
    submitted_ms: int
    prompt: str
    steps: tuple[bytes, ...]


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    number = 0
    for shift in range(0, 64, 7):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        number |= (byte & 127) << shift
        if byte < 128:
            return number, offset
    _invalid("invalid integer")


def _fields(data: bytes) -> dict[int, list[int | bytes]]:
    """Read scalar and length-delimited fields of Cursor's local turn records."""
    offset = 0
    result: dict[int, list[int | bytes]] = {}
    while offset < len(data):
        tag, offset = _varint(data, offset)
        field, kind = divmod(tag, 8)
        if not field:
            _invalid("invalid field")
        value: int | bytes
        if kind == 0:
            value, offset = _varint(data, offset)
        elif kind in (1, 2, 5):
            if kind == 2:
                width, offset = _varint(data, offset)
            else:
                width = 8 if kind == 1 else 4
            if offset + width > len(data):
                _invalid("truncated field")
            value = data[offset : offset + width]
            offset += width
        else:
            _invalid("unsupported field")
        result.setdefault(field, []).append(value)
    return result


def _one(fields: dict[int, list[int | bytes]], key: int, cls: type[_Field]) -> _Field:
    values = fields.get(key, [])
    if len(values) != 1 or not isinstance(values[0], cls):
        _invalid(f"missing field {key}")
    return values[0]


def _blob(db: sqlite3.Connection, digest: bytes | str) -> bytes:
    key = digest.hex() if isinstance(digest, bytes) else digest
    if not _DIGEST.fullmatch(key):
        _invalid("invalid reference")
    row = db.execute("SELECT value FROM cursorDiskKV WHERE key = ?", (f"agentKv:blob:{key}",)).fetchone()
    if row is None or not isinstance(row[0], bytes):
        _invalid("missing record")
    return row[0]


def _range(root: dict[str, Any], name: str) -> range:
    bounds = root.get(name)
    if (
        not isinstance(bounds, list)
        or len(bounds) != 2
        or any(type(value) is not int for value in bounds)
        or not 0 <= bounds[0] <= bounds[1] <= 1_000_000_000
    ):
        _invalid(f"unsupported {name}")
    return range(*bounds)


def _list_refs(db: sqlite3.Connection, name: str, indexes: range) -> list[bytes]:
    if not indexes:
        return []
    low = f"agentHost:{name}:{indexes.start:012d}"
    high = f"agentHost:{name}:{indexes.stop:012d}"
    rows = db.execute(
        "SELECT key, value FROM cursorDiskKV WHERE key >= ? AND key < ? ORDER BY key", (low, high)
    ).fetchall()
    if len(rows) != len(indexes) or any(
        key != f"agentHost:{name}:{index:012d}" or not isinstance(value, bytes) or len(value) != 32
        for (key, value), index in zip(rows, indexes, strict=True)
    ):
        _invalid(f"incomplete {name}")
    return [value for _, value in rows]


def _turn(db: sqlite3.Connection, ref: bytes | str) -> _StoredTurn:
    # Turn field 3 is the generation UUID. The user record has the original
    # text and creation time, before any wrapped model prompt is constructed.
    fields = _fields(_one(_fields(_blob(db, ref)), 1, bytes))
    user = _fields(_blob(db, _one(fields, 1, bytes)))
    if 3 not in fields:
        _unsupported("missing submission identity")
    generation = _one(fields, 3, bytes).decode()
    submitted_ms = _one(user, 25, int) if 25 in user else 0
    if not generation:
        _unsupported("empty submission identity")
    steps = tuple(ref for ref in fields.get(2, []) if isinstance(ref, bytes))
    return _StoredTurn(generation, submitted_ms, _one(user, 1, bytes).decode(), steps)


def _prompt_outputs(db: sqlite3.Connection, refs: list[bytes]) -> dict[str, list[dict[str, Any]]]:
    output: dict[str, list[dict[str, Any]]] = {}
    request = None
    for ref in refs:
        message = json.loads(_blob(db, ref))
        if message.get("role") == "user":
            request = message.get("providerOptions", {}).get("cursor", {}).get("requestId")
        elif isinstance(request, str) and message.get("role") in {"assistant", "tool"}:
            output.setdefault(request, []).append(message)
    return output


def _active_turns(
    db: sqlite3.Connection, session_id: str, *, require_time: bool = True
) -> tuple[list[_StoredTurn], int, range]:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ItemTable'").fetchone() is None:
        _missing_manifest("missing manifest table")
    row = db.execute("SELECT value FROM ItemTable WHERE key = 'agentHost:sessionManifest'").fetchone()
    if row is None:
        _missing_manifest("missing manifest row")
    manifest = json.loads(row[0])
    if manifest.get("manifestVersion") is None:
        _missing_manifest("missing manifest version")
    if manifest.get("manifestVersion") != 2:
        _unsupported("unsupported manifest version")
    if manifest.get("sessionId") != session_id:
        _invalid("session identity mismatch")
    root_blob = _blob(db, manifest["latestRootBlobIdHex"])
    end = 4 + int.from_bytes(root_blob[:4], "little")
    root = json.loads(root_blob[4:end])
    if end > len(root_blob):
        _invalid("incomplete root")
    if root.get("version") != 1:
        _unsupported("unsupported root version")
    refs: list[bytes | str] = list(_list_refs(db, "turns", _range(root, "turns")))
    historical_count = len(refs)
    if root.get("lastTurn"):
        refs.append(root["lastTurn"])
    turns = [_turn(db, ref) for ref in refs]
    if require_time and any(turn.submitted_ms <= 0 for turn in turns):
        _unsupported("missing submission time")
    return turns, historical_count, _range(root, "body")


def supports_native_order(path: Path) -> bool | None:
    """Return False for an older format and None for an unrecognized file."""
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            _active_turns(db, path.parent.name)
    except _MissingManifest:
        return None
    except _UnsupportedConversation:
        return False
    except (sqlite3.Error, KeyError, TypeError, ValueError, AttributeError):
        # Leave temporary read failures to the normal retry path.
        return True
    return True


def _text_step(db: sqlite3.Connection, ref: bytes) -> str:
    fields = _fields(_blob(db, ref))
    return _one(_fields(_one(fields, 1, bytes)), 1, bytes).decode() if 1 in fields else ""


def _historical_reply(
    db: sqlite3.Connection, earlier_steps: tuple[bytes, ...], final: str
) -> tuple[dict[str, Any], ...]:
    """Read saved text steps for a turn outside the model's current context."""
    texts = [_text_step(db, ref) for ref in earlier_steps]
    content = [{"type": "text", "text": text} for text in [*texts, final] if text.strip()]
    return ({"role": "assistant", "content": content},)


def _read_snapshot(db: sqlite3.Connection, session_id: str, *, require_time: bool = True) -> list[OrderedTurn]:
    turns, historical_count, body = _active_turns(db, session_id, require_time=require_time)
    outputs = _prompt_outputs(db, _list_refs(db, "prompt", body))
    result = []
    for index, turn in enumerate(turns):
        output = tuple(outputs.get(turn.generation, []))
        saved_reply = _text_step(db, turn.steps[-1]) if turn.steps else ""
        from_history = index < historical_count and not output and bool(saved_reply.strip())
        if from_history:
            output = _historical_reply(db, turn.steps[:-1], saved_reply)
        result.append(
            OrderedTurn(
                turn.generation,
                turn.submitted_ms,
                turn.prompt,
                output,
                prompt_digest(saved_reply) if saved_reply.strip() else None,
                from_history,
            )
        )
    return result


def _read_turns(path: Path, *, require_time: bool) -> list[OrderedTurn]:
    """Read one committed root and its referenced turns in a read-only transaction."""
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            return _read_snapshot(db, path.parent.name, require_time=require_time)
    except (sqlite3.Error, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise TranscriptReadError(path, exc) from exc


def read_ordered_turns(path: Path) -> list[OrderedTurn]:
    return _read_turns(path, require_time=True)


def saved_replies(path: Path) -> dict[str, tuple[str, str]]:
    """Verify reply text for successful stops without using an undated turn for ordering."""
    return {
        prompt_digest(turn.generation): (prompt_digest(turn.prompt), turn.saved_reply_digest)
        for turn in _read_turns(path, require_time=False)
        if turn.saved_reply_digest and native_reply_complete(turn, "completed", None)
    }


def _has_final_reply(output: tuple[dict[str, Any], ...]) -> bool:
    # The daemon commits intermediate tool calls to the prompt body.
    if not output or output[-1].get("role") != "assistant":
        return False
    kinds = {block.get("type") for block in output[-1].get("content", []) if isinstance(block, dict)}
    return "text" in kinds and "tool-call" not in kinds


def native_reply_complete(turn: OrderedTurn, status: str | None, response_digest: str | None) -> bool:
    if status in {"aborted", "error"}:
        return False
    if not _has_final_reply(turn.output):
        return False
    if turn.recovered_from_history:
        # The compacted context no longer has the provider's final message.
        # A response hook still identifies the independently saved final step.
        if response_digest is not None:
            return response_digest == turn.saved_reply_digest
        return status == "completed"
    message = turn.output[-1]
    options = message.get("providerOptions")
    cursor = options.get("cursor") if isinstance(options, dict) else None
    provider_id = cursor.get("modelProviderMessageId") if isinstance(cursor, dict) else None
    reply = "\n".join(
        block["text"]
        for block in message["content"]
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    )
    digest = prompt_digest(reply)
    if response_digest is not None and digest != response_digest:
        return False
    if status == "completed" and response_digest is not None:
        return True
    # A provider identifier alone does not show that the saved text is
    # complete. For a missing hook, compare the body to the saved turn step.
    return (
        (status == "completed" or response_digest is not None)
        and isinstance(provider_id, str)
        and bool(provider_id)
        and digest == turn.saved_reply_digest
    )


def records_for_turn(turn: OrderedTurn) -> list[str]:
    """Project the stored response, omitting model reasoning and provider metadata."""
    if not _has_final_reply(turn.output):
        return []
    response = []
    for message in turn.output:
        blocks = []
        for block in message.get("content", []):
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                blocks.append({"type": "text", "text": block["text"]})
            elif kind == "tool-call":
                blocks.append({
                    "type": "tool_use",
                    "name": block.get("toolName"),
                    "input": block.get("input", block.get("args")),
                })
            elif kind == "tool-result":
                blocks.append({"type": "tool_result", "tool_use_id": block.get("toolCallId")})
        if blocks:
            response.append(json.dumps({"role": "assistant", "message": {"content": blocks}}, ensure_ascii=False))
    if not response:
        return []
    prompt = json.dumps(
        {"role": "user", "message": {"content": turn.prompt}, "timestamp": turn.submitted_ms}, ensure_ascii=False
    )
    return [prompt, *response]
