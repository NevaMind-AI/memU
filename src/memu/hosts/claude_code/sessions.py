"""Claude Code's session log: ``~/.claude/projects/<escaped-cwd>/*.jsonl``.

The whole of what makes this host Claude Code. Everything the bridging task does
with these records is host-agnostic and lives in :mod:`memu.hosts.bridging`.

Claude Code keeps one directory per project — the project's absolute path with
``/`` flattened to ``-`` (``/Users/a/proj`` → ``-Users-a-proj``) — and one JSONL
file per session inside it, named by the session UUID. Subagent transcripts land
in a sibling subdirectory per session and are picked up by the same recursive
glob.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

from memu.hosts.base import RecordKind, TranscriptSource, TranscriptTrack
from memu.hosts.bridging.dehydrate import project_message_envelope
from memu.hosts.claude_records import classify_claude_record

SESSION_DIR = "~/.claude/projects"

_RECORD_PRIVATE_FIELDS = frozenset({
    "attributionMcpServer",
    "attributionMcpTool",
    "attributionSkill",
    "cwd",
    "effort",
    "entrypoint",
    "gitBranch",
    "isCompactSummary",
    "isMeta",
    "isSidechain",
    "isVisibleInTranscriptOnly",
    "origin",
    "parentUuid",
    "permissionMode",
    "promptId",
    "promptSource",
    "sessionId",
    "sourceToolAssistantUUID",
    "sourceToolUseID",
    "timestamp",
    "toolDenialKind",
    "toolUseResult",
    "userType",
    "uuid",
    "version",
})
_MESSAGE_PRIVATE_FIELDS = frozenset({"id", "model", "stop_details", "stop_reason", "usage"})


def _remember_questions(content: list[Any], pending: dict[str, list[str]]) -> None:
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("name") != "AskUserQuestion":
            continue
        call_id, payload = block.get("id"), block.get("input")
        questions = payload.get("questions") if isinstance(payload, dict) else None
        if isinstance(call_id, str) and call_id.strip() and isinstance(questions, list):
            pending[call_id] = [
                q["question"]
                for q in questions
                if isinstance(q, dict) and isinstance(q.get("question"), str) and q["question"].strip()
            ]


def _include_answers(entry: dict[str, Any], pending: dict[str, list[str]]) -> bool:
    """Match structured answers to the original AskUserQuestion call within this file."""
    message = entry.get("message")
    if not isinstance(message, dict) or entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    content = message.get("content")
    if not isinstance(content, list) or message.get("role") != entry.get("type"):
        return False
    if entry.get("type") == "assistant":
        _remember_questions(content, pending)
        return False
    if entry.get("type") != "user":
        return False

    result = entry.get("toolUseResult")
    answers = result.get("answers") if isinstance(result, dict) else None
    for idx, block in enumerate(content):
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        tool_id = block.get("tool_use_id")
        questions = pending.pop(tool_id, []) if isinstance(tool_id, str) else []
        if block.get("is_error") or not isinstance(answers, dict):
            continue
        pairs = [
            f"Question: {q}\nUser answer: {answers[q]}"
            for q in questions
            if isinstance(answers.get(q), str) and answers[q].strip()
        ]
        if pairs:
            content.insert(idx, {"type": "text", "text": "\n".join(pairs), "_memu_answer": True})
            return True
    return False


def _extract_compact_summary(entry: dict[object, object]) -> str | None:
    if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
        return ""
    if entry.get("isCompactSummary") is not True:
        return None
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [b.get("text", "") for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)]
        return "\n".join(t for t in texts if t)
    return ""


class ClaudeCodeTranscriptSource(TranscriptSource):
    """Claude Code writes one JSON object per line, usually one content block per record.

    A record whose ``type`` is ``user`` or ``assistant`` wraps an API-shaped
    ``message``; its content blocks say what the record is. Most records carry a
    single block, but multi-block records occur in real logs (``text`` alongside
    the ``tool_use`` calls it narrates, ``thinking`` alongside ``tool_use``) — a
    ``text`` block wins. ``text`` (or a plain-string user message) is a
    conversation turn; ``tool_use`` and ``tool_result`` are the tool record and
    its output — Claude Code logs the result as a *user*-typed record, so the
    role alone cannot classify. Matched AskUserQuestion answers also carry
    the user's selections as text for the memory job. Everything else — ``thinking`` blocks,
    meta-injected user records (``isMeta``), and the non-message types
    (``queue-operation``, ``attachment``, ``system``, ``pr-link``,
    ``last-prompt``, ``summary``) — is noise the mining jobs should never see.
    """

    name: ClassVar[str] = "claude-code"

    def __init__(self, session_dir: str | Path = SESSION_DIR) -> None:
        self._root = Path(os.path.expanduser(str(session_dir)))

    def root(self) -> Path:
        return self._root

    def session_id(self, path: Path) -> str:
        """The session that *owns* this transcript, which is not always its name.

        Subagent transcripts nest under the session that spawned them, and the
        nesting has more than one shape — on a real machine
        (703 transcripts) they are ``<slug>/<sessionId>/subagents/agent-<id>.jsonl``
        and ``<slug>/<sessionId>/subagents/workflows/wf_<id>/agent-<id>.jsonl``.
        So the owner is not the parent directory, which is ``subagents`` or a
        workflow id; it is always the *first* directory under the project slug.
        Reading it positionally that way also survives whatever level Claude Code
        adds next.

        The owner is what matters for skipping a bridging run (#606): if a run
        spawns a subagent, the child's transcript is just as much memU's own
        bookkeeping as the parent's.
        """
        parts = path.relative_to(self.root()).parts
        return parts[1] if len(parts) > 2 else path.stem

    def _iter_jsonl_records(self, path: Path) -> Iterator[str]:
        # Read through the committed prefix too: a user can answer after the last
        # prepare. Keep one record per source line so existing cursors stay valid.
        pending: dict[str, list[str]] = {}
        for record in super()._iter_jsonl_records(path):
            if "AskUserQuestion" in record or (pending and "tool_result" in record):
                try:
                    entry = json.loads(record)
                except json.JSONDecodeError:
                    entry = None
                if isinstance(entry, dict) and _include_answers(entry, pending):
                    record = json.dumps(entry, ensure_ascii=False)
            yield record

    def classify(self, record: str) -> RecordKind:
        return classify_claude_record(record)

    def sanitize(self, path: Path, record: str) -> str:
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return record
        if not isinstance(entry, dict):
            return record

        changed = False
        for field in _RECORD_PRIVATE_FIELDS:
            if field in entry:
                del entry[field]
                changed = True

        message = entry.get("message")
        if isinstance(message, dict):
            for field in _MESSAGE_PRIVATE_FIELDS:
                if field in message:
                    del message[field]
                    changed = True

        return json.dumps(entry, ensure_ascii=False) if changed else record

    def project_track(self, clean: str, track: TranscriptTrack) -> str | None:
        # The skill transcript already contains the tool result.
        if '"_memu_answer"' in clean:
            entry = json.loads(clean)
            message = entry.get("message") if isinstance(entry, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                return project_message_envelope(clean, track)
            for idx, block in enumerate(content):
                if isinstance(block, dict) and block.pop("_memu_answer", False):
                    if track == "skill":
                        content.pop(idx)
                    break
            clean = json.dumps(entry, ensure_ascii=False)
        return project_message_envelope(clean, track)

    def compaction_summary(self, record: str) -> str | None:
        try:
            entry = json.loads(record)
        except json.JSONDecodeError:
            return None
        return _extract_compact_summary(entry) if isinstance(entry, dict) else None
