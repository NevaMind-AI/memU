"""Unit tests for memory-job instruction generation and lightweight memory indexing."""

from __future__ import annotations

from pathlib import Path

import pytest

from memu.app.memorize import instructions
from memu.hosts import templates


def test_embedded_memory_template_preserves_placeholder_contract_and_rules() -> None:
    assert templates._valid(instructions.MEMORY_JOB_TEMPLATE, templates.REQUIRED_KEYS[templates.MEMORY_JOB])
    assert "<domain>-<topic>-<anchor>" in instructions.MEMORY_JOB_TEMPLATE
    assert "no-op" in instructions.MEMORY_JOB_TEMPLATE.lower()
    assert "1200" in instructions.MEMORY_JOB_TEMPLATE
    assert "1500" in instructions.MEMORY_JOB_TEMPLATE
    assert "routing cues, not proof of coverage" in instructions.MEMORY_JOB_TEMPLATE
    assert "primary natural language" in instructions.MEMORY_JOB_TEMPLATE
    assert "Multi-branch long sessions" in instructions.MEMORY_JOB_TEMPLATE
    assert "Explicit stances, binary choices, scope limits" in instructions.MEMORY_JOB_TEMPLATE


def test_memory_index_handles_empty_or_missing_dir(tmp_path: Path) -> None:
    memory_dir = tmp_path / "memory"
    instructions.prepare_instruction_jobs(
        tmp_path / "jobs",
        tmp_path / "sessions",
        tmp_path / "staged-memory",
        tmp_path / "skill",
        tmp_path / "resource-log",
        1,
        read_memory_dir=memory_dir,
        read_skill_dir=tmp_path / "mirror-skill",
    )
    assert not memory_dir.exists()
    job_text = (tmp_path / "jobs" / "1.txt").read_text(encoding="utf-8")
    assert "## Existing memory index (snapshot at prepare)" in job_text
    assert "(no existing memory files yet" in job_text
    skill_text = (tmp_path / "jobs" / "2.txt").read_text(encoding="utf-8")
    assert "## Existing memory index" not in skill_text


def test_memory_index_lists_path_name_chars_and_single_line_description(tmp_path: Path) -> None:
    memory_dir = tmp_path / "memory"
    memory_dir.mkdir(parents=True)
    body = "First durable line.\nSecond line with concrete context."
    (memory_dir / "proj-api-auth.md").write_text(
        f"---\nname: proj-api-auth\ndescription: Auth notes\n---\n{body}",
        encoding="utf-8",
    )
    nested = memory_dir / "sub"
    nested.mkdir()
    (nested / "ops-ci-runner.markdown").write_text(
        "---\nname: ops-ci-runner\ndescription: \n---\nUse python -m pytest.",
        encoding="utf-8",
    )
    (memory_dir / "ignore.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    instructions.prepare_instruction_jobs(
        tmp_path / "jobs",
        tmp_path / "sessions",
        tmp_path / "staged-memory",
        tmp_path / "skill",
        tmp_path / "resource-log",
        1,
        read_memory_dir=memory_dir,
        read_skill_dir=tmp_path / "mirror-skill",
    )
    job_text = (tmp_path / "jobs" / "1.txt").read_text(encoding="utf-8")
    assert f"- `proj-api-auth.md` | name: `proj-api-auth` | {len(body)} chars | description: Auth notes" in job_text
    assert (
        f"- `sub/ops-ci-runner.markdown` | name: `ops-ci-runner` | {len('Use python -m pytest.')} chars | description: (no description)"
        in job_text
    )
    assert "ignore.png" not in job_text
    assert "## Existing memory index" not in (tmp_path / "jobs" / "2.txt").read_text(encoding="utf-8")


def test_memory_index_degrades_gracefully_on_unparsed_frontmatter(tmp_path: Path) -> None:
    memory_dir = tmp_path / "memory"
    memory_dir.mkdir()
    bad_file = memory_dir / "orphan-note.md"
    bad_text = "Just raw markdown without frontmatter yet"
    bad_file.write_text(bad_text, encoding="utf-8")

    instructions.prepare_instruction_jobs(
        tmp_path / "jobs",
        tmp_path / "sessions",
        tmp_path / "staged-memory",
        tmp_path / "skill",
        tmp_path / "resource-log",
        1,
        read_memory_dir=memory_dir,
        read_skill_dir=tmp_path / "mirror-skill",
    )
    job_text = (tmp_path / "jobs" / "1.txt").read_text(encoding="utf-8")
    assert (
        f"- `orphan-note.md` | name: `orphan-note` | {len(bad_text)} chars | description: (unparsed frontmatter"
        in job_text
    )


def test_memory_index_caps_overflow_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    memory_dir = tmp_path / "memory"
    memory_dir.mkdir()
    for i in range(4):
        (memory_dir / f"item-{i:02d}.md").write_text(
            f"---\nname: item-{i:02d}\ndescription: desc {i}\n---\nfact {i}",
            encoding="utf-8",
        )
    monkeypatch.setattr(instructions, "_MAX_INDEX_ENTRIES", 2)

    instructions.prepare_instruction_jobs(
        tmp_path / "jobs",
        tmp_path / "sessions",
        tmp_path / "staged-memory",
        tmp_path / "skill",
        tmp_path / "resource-log",
        1,
        read_memory_dir=memory_dir,
        read_skill_dir=tmp_path / "mirror-skill",
    )
    job_text = (tmp_path / "jobs" / "1.txt").read_text(encoding="utf-8")
    assert "item-00.md" in job_text
    assert "item-01.md" in job_text
    assert "item-02.md" not in job_text
    assert "2 more files omitted" in job_text
