from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import JsonValue

from memu.app.memorize.dehydrate import (
    compact_tool_arguments_string,
    compact_tool_content,
    compact_tool_mapping,
    strip_transport_noise,
)
from memu.app.memorize.input import (
    MemorizeInput,
    MessageInput,
    SkillInputItem,
    ToolCallInput,
    project_memory,
    project_skill,
)
from memu.app.memorize.windowing import (
    MEMORY_WINDOW_BYTES,
    SKILL_WINDOW_BYTES,
    EmittedOutput,
    ProjectedItem,
    plan_outputs,
    serialize_windows_metadata,
    window_projected,
)


@dataclass(frozen=True)
class MaterializedConversation:
    """The transcript pair produced for one developer-supplied session."""

    memory_path: Path
    skill_path: Path


def _dump_item(item: SkillInputItem) -> dict[str, JsonValue]:
    # Omit absent optional metadata, but retain explicit JSON null values such
    # as tool arguments whose default is an empty object rather than None.
    optional_none = {
        name for name, field in type(item).model_fields.items() if getattr(item, name) is None and field.default is None
    }
    return item.model_dump(mode="json", exclude=optional_none)


def _serialize_items(items: Sequence[SkillInputItem]) -> str:
    return "".join(
        json.dumps(
            _dump_item(item),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
        for item in items
    )


def _atomic_write_text(path: Path, content: str) -> None:
    fd, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temporary_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary_name)
        raise


def materialize_memorize_input(
    memorize_input: MemorizeInput,
    out_dir: Path,
    *,
    session_index: int = 1,
    clear: bool = True,
) -> MaterializedConversation:
    """Write one session's memory and skill JSONL projections."""

    out_dir.mkdir(parents=True, exist_ok=True)
    if clear:
        for stale in out_dir.glob("*.jsonl"):
            stale.unlink()

    memory_path = out_dir / f"{session_index}.jsonl"
    skill_path = out_dir / f"{session_index}_full.jsonl"
    _atomic_write_text(memory_path, _serialize_items(project_memory(memorize_input)))
    _atomic_write_text(skill_path, _serialize_items(project_skill(memorize_input)))
    return MaterializedConversation(memory_path=memory_path, skill_path=skill_path)


def _output_paths(out_dir: Path, index: int) -> MaterializedConversation:
    return MaterializedConversation(out_dir / f"{index}.jsonl", out_dir / f"{index}_full.jsonl")


def write_outputs(out_dir: Path, outputs: list[EmittedOutput]) -> list[MaterializedConversation]:
    """Materialize the planned two-track outputs, including batch metadata."""
    transcripts = []
    for index, output in enumerate(outputs, start=1):
        transcript = _output_paths(out_dir, index)
        _atomic_write_text(transcript.memory_path, "\n".join(output.memory_lines) + "\n")
        _atomic_write_text(transcript.skill_path, "\n".join(output.skill_lines) + "\n")
        transcripts.append(transcript)
    if outputs:
        _atomic_write_text(out_dir / ".windows.json", serialize_windows_metadata(outputs))
    return transcripts


def _project_item(index: int, item: SkillInputItem) -> ProjectedItem:
    record = _dump_item(item)
    if isinstance(item, MessageInput):
        record["content"] = strip_transport_noise(item.content)
    elif isinstance(item, ToolCallInput):
        arguments = item.arguments
        record["arguments"] = (
            compact_tool_arguments_string(arguments)[0]
            if isinstance(arguments, str)
            else compact_tool_mapping(arguments)[0]
        )
    else:
        record["content"] = compact_tool_content(item.content)[0]
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    return ProjectedItem(
        abs_line=index,
        end_line=index + 1,
        is_compaction_start=False,
        compaction_summary=None,
        is_turn_start=isinstance(item, MessageInput) and item.role == "user",
        memory_line=line if isinstance(item, MessageInput) else None,
        skill_line=line,
        timestamp=None,
    )


def materialize_memorize_inputs(
    memorize_inputs: Sequence[MemorizeInput], out_dir: Path, *, windowed: bool = False
) -> list[MaterializedConversation]:
    """Write numbered projections; optionally dehydrate and window large sessions."""
    (out_dir / ".windows.json").unlink(missing_ok=True)
    if windowed:
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.jsonl"):
            stale.unlink()
        windows = [
            window_projected(
                [_project_item(index, item) for index, item in enumerate(session.items)],
                key=str(number),
                session_id=str(number),
                total_source_lines=len(session.items),
                base_cursor={},
            )
            for number, session in enumerate(memorize_inputs, start=1)
        ]
        outputs = plan_outputs(
            windows[::-1],
            max_jobs=sum(map(len, windows)),
            coalesce_small_sessions=False,
            memory_budget_bytes=MEMORY_WINDOW_BYTES,
            skill_budget_bytes=SKILL_WINDOW_BYTES,
            include_prior_context=False,
        )
        return write_outputs(out_dir, outputs)

    return [
        materialize_memorize_input(item, out_dir, session_index=index, clear=index == 1)
        for index, item in enumerate(memorize_inputs, start=1)
    ]
