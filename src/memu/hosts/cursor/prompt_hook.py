"""Cursor beforeSubmitPrompt retrieval hook with recall_sync support."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from memu.config_schema import typed_value
from memu.env import LONG_QUERY_CHARS, env
from memu.hosts.bridging import self_sessions
from memu.hosts.cursor import submissions
from memu.hosts.retrieval import QueryKind, render_context, retrieve

MAX_DIRECT_QUERY_CHARS = 800


def recall_sync_enabled() -> bool:
    return bool(typed_value("MEMU_CURSOR_RECALL_SYNC", env("MEMU_CURSOR_RECALL_SYNC") or "true"))


async def recall_settings(_args: argparse.Namespace) -> int:
    print(json.dumps({"recall_sync": recall_sync_enabled()}))
    return 0


async def prompt_hook(args: argparse.Namespace) -> int:
    started = time.monotonic()
    trace: dict[str, Any] = {
        "observed_at": datetime.now(UTC).isoformat(),
        "hook": "beforeSubmitPrompt",
        "recall_sync": recall_sync_enabled(),
        "status": "started",
    }
    output: dict[str, Any] = {"continue": True}
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict) or event.get("hook_event_name") != "beforeSubmitPrompt":
            raise ValueError("Expected a Cursor beforeSubmitPrompt event")  # noqa: TRY003, TRY301
        prompt = event.get("prompt")
        if not isinstance(prompt, str):
            raise TypeError("Expected prompt to be a string")  # noqa: TRY003, TRY301
        trace["conversation_id"] = event.get("conversation_id")
        if os.environ.get(self_sessions.BRIDGING_RUN_ENV, "").strip() or not prompt.strip():
            trace["status"] = "input_skipped"
        else:
            submissions.record_prompt(Path(args.base_dir).expanduser(), event, prompt)
            if not trace["recall_sync"]:
                trace["status"] = "sync_disabled"
            else:
                query = prompt[:MAX_DIRECT_QUERY_CHARS].strip()
                kind: QueryKind = "long" if sum(not char.isspace() for char in prompt) >= LONG_QUERY_CHARS else "short"
                trace.update(
                    query=query,
                    query_kind=kind,
                    query_source="prefix" if len(prompt) > MAX_DIRECT_QUERY_CHARS else "prompt",
                    prompt_chars=len(prompt),
                    query_chars=len(query),
                    prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                )
                remaining = max(0.001, 40 - (time.monotonic() - started))
                memories = await asyncio.wait_for(retrieve(query, query_kind=kind), timeout=remaining)
                counts = {layer: len(memories.get(layer, [])) for layer in ("hits", "resources")}
                trace.update(
                    status="context_returned" if any(counts.values()) else "empty_result",
                    retrieve_result=memories,
                    counts=counts,
                    returned_counts=counts,
                    omitted_counts=dict.fromkeys(counts, 0),
                )
                if any(counts.values()):
                    context = render_context(memories)
                    trace["additional_context"] = context
                    output["additional_context"] = context
    except Exception as exc:
        trace.update(status="failed", error=str(exc), error_type=type(exc).__name__)
    trace["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    try:
        directory = Path(args.base_dir).expanduser() / "log/hooks/retrieve"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{uuid4()}.json").write_text(
            json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(f"memU retrieval log failed: {exc}", file=sys.stderr)
    print(json.dumps(output, ensure_ascii=False))
    if trace["status"] == "failed":
        print(f"{trace['error_type']}: {trace['error']}", file=sys.stderr)
    return 0
