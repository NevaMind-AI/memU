"""OpenClaw before_prompt_build retrieval hook with recall_sync support."""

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
from memu.hosts.bridging import Layout, self_sessions
from memu.hosts.openclaw.memorize_hook import is_person_session_key
from memu.hosts.retrieval import QueryKind, render_context, retrieve

MAX_DIRECT_QUERY_CHARS = 800


def recall_sync_enabled() -> bool:
    return bool(typed_value("MEMU_OPENCLAW_RECALL_SYNC", env("MEMU_OPENCLAW_RECALL_SYNC") or "true"))


async def recall_settings(_args: argparse.Namespace) -> int:
    print(json.dumps({"recall_sync": recall_sync_enabled()}))
    return 0


async def prompt_hook(args: argparse.Namespace) -> int:
    started = time.monotonic()
    trace: dict[str, Any] = {
        "observed_at": datetime.now(UTC).isoformat(),
        "hook": "before_prompt_build",
        "recall_sync": recall_sync_enabled(),
        "status": "started",
    }
    output: dict[str, Any] = {}
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict) or event.get("hook_event_name") != "before_prompt_build":
            raise ValueError("Expected an OpenClaw before_prompt_build event")  # noqa: TRY003, TRY301
        prompt = event.get("prompt")
        if not isinstance(prompt, str):
            raise TypeError("Expected prompt to be a string")  # noqa: TRY003, TRY301
        session_key = event.get("session_key") or ""
        agent_id = event.get("agent_id") or "main"
        session_id = event.get("session_id") or ""
        if not isinstance(session_key, str) or not isinstance(agent_id, str) or not isinstance(session_id, str):
            raise TypeError("OpenClaw hook session fields must be strings")  # noqa: TRY003, TRY301
        trace.update(agent_id=agent_id, session_key=session_key, session_id=session_id)
        layout = Layout.default("openclaw", args.base_dir)
        known_self = set(self_sessions.load(layout.self_sessions))
        scoped_id = f"{agent_id}/{session_id}" if session_id.strip() else ""
        if (
            os.environ.get(self_sessions.BRIDGING_RUN_ENV, "").strip()
            or not is_person_session_key(session_key)
            or (scoped_id and scoped_id in known_self)
            or not prompt.strip()
        ):
            trace["status"] = "input_skipped"
        elif not trace["recall_sync"]:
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
                output["prependContext"] = context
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
