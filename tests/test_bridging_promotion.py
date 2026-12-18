"""State advances on durable success, not on intent (#518).

The session cursor is staged by ``prepare`` and promoted only by a successful
``commit``; the memory snapshot is bootstrapped once and re-taken only by a
successful ``commit``. These pin the four behaviors that make the pipeline
at-least-once instead of at-most-once: a bare prepare is harmless, a repeated
prepare re-offers the same sessions, a completed cycle advances exactly once,
and files written by a run that died before commit stay committable.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from memu.hosts.base import RecordKind, TranscriptSource
from memu.hosts.bridging import Layout, commit, prepare


class FakeSource(TranscriptSource):
    name = "fake"

    def __init__(self, root: pathlib.Path) -> None:
        self._root = root

    def root(self) -> pathlib.Path:
        return self._root

    def classify(self, record: str) -> RecordKind:
        return RecordKind.MESSAGE


class FakeService:
    """Stands in for the store: records commits, serves an empty mirror."""

    def __init__(self) -> None:
        self.committed: list[dict[str, Any]] = []

    async def list_all_recall_files(
        self, where: Any = None, *, cursor: str | None = None, limit: int = 100
    ) -> dict[str, Any]:
        return {"recall_files": [], "next_cursor": None}

    async def commit_results(self, recall_files: Any, resource: Any) -> dict[str, Any]:
        self.committed.append({"recall_files": recall_files, "resource": resource})
        return {"recall_files": recall_files, "resources": resource}


@pytest.fixture()
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FakeSource, Layout, FakeService]:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "s1.jsonl").write_text('{"role":"user","content":"hi"}\n{"role":"assistant","content":"yo"}\n')

    layout = Layout.default(host="fake", base=tmp_path / "memu")
    service = FakeService()
    import memu.hosts.bridging.pipeline as pipeline

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: service)
    return FakeSource(logs), layout, service


@pytest.mark.parametrize("tracks", [(), ("memory",), ("skill",), ("memory", "skill")])
async def test_prepare_initializes_tracks_after_mirroring(rig, monkeypatch, tracks) -> None:
    from unittest.mock import AsyncMock

    import memu.hosts.bridging.pipeline as pipeline

    source, layout, service = rig
    pages = [
        {
            "recall_files": [{"name": f"test-{track}", "track": track, "description": "existing", "content": track}],
            "next_cursor": str(index + 1) if index + 1 < len(tracks) else None,
        }
        for index, track in enumerate(tracks)
    ] or [{"recall_files": [], "next_cursor": None}]
    listing = AsyncMock(side_effect=pages)
    monkeypatch.setattr(service, "list_all_recall_files", listing)
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _key, fallback: fallback)

    assert await prepare(source, layout, verify_command="x verify-resources") == 1

    for track in ("memory", "skill"):
        directory = layout.base / track
        files = list(directory.iterdir())
        assert len(files) == (1 if track in tracks else 0)
        if files:
            assert files[0].read_text(encoding="utf-8") == (
                f"---\nname: test-{track}\ndescription: existing\n---\n{track}"
            )
    assert [call.kwargs["cursor"] for call in listing.await_args_list] == [
        None,
        *[str(index) for index in range(1, len(pages))],
    ]
    assert len(list(layout.jobs.glob("*.txt"))) == 3

    await commit(layout)

    assert service.committed == [{"recall_files": [], "resource": []}]
    assert layout.session_manifest.exists()
    assert not layout.session_manifest_pending.exists()
    assert list(layout.jobs.glob("*.txt")) == []
    assert list(layout.sessions.glob("*.jsonl")) == []


@pytest.mark.parametrize("content", ["", " \n\t"])
async def test_prepare_removes_empty_memory_mirror(rig, monkeypatch, content) -> None:
    from unittest.mock import AsyncMock

    import memu.hosts.bridging.pipeline as pipeline

    source, layout, service = rig
    layout.mirror_memory.mkdir(parents=True)
    old = layout.mirror_memory / "empty.md"
    old.write_text("old local content", encoding="utf-8")
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _key, fallback: fallback)
    monkeypatch.setattr(
        service,
        "list_all_recall_files",
        AsyncMock(
            return_value={
                "recall_files": [
                    {"name": "empty", "track": "memory", "content": content},
                    {"name": "new-empty", "track": "memory", "content": content},
                    {"name": "empty", "track": "skill", "content": content},
                ],
                "next_cursor": None,
            }
        ),
    )
    await prepare(source, layout, verify_command="x verify-resources")
    assert not old.exists()
    assert not (layout.mirror_memory / "new-empty.md").exists()
    assert (layout.mirror_skill / "empty.md").exists()
    assert list(layout.memory.iterdir()) == []
    assert list(layout.skill.iterdir()) == []


@pytest.mark.parametrize("fail", [False, True])
async def test_commit_removes_submitted_empty_memory_only_after_success(rig, monkeypatch, fail) -> None:
    from unittest.mock import AsyncMock

    import memu.hosts.bridging.pipeline as pipeline

    source, layout, service = rig
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _key, fallback: fallback)
    await prepare(source, layout, verify_command="x verify-resources")
    run_id = layout.active_run_id()
    assert run_id is not None
    run_dir = layout.run_workspace(run_id).base
    memory = layout.memory / "different-filename.md"
    memory.write_text("---\nname: empty\ndescription: keep\nempty: true\n---\n \t\n", encoding="utf-8")
    skill = layout.skill / "empty.md"
    skill.write_text("---\nname: empty\n---\n", encoding="utf-8")
    before = layout.memory_manifest.read_bytes()
    if fail:
        monkeypatch.setattr(service, "commit_results", AsyncMock(side_effect=RuntimeError("backend failed")))
        with pytest.raises(RuntimeError, match="backend failed"):
            await commit(layout)
        assert memory.exists()
        assert skill.exists()
        assert layout.memory_manifest.read_bytes() == before
        assert layout.session_manifest_pending.exists()
    else:
        await commit(layout)
        assert not memory.exists()
        assert not run_dir.exists()
        assert not (layout.mirror_memory / "empty.md").exists()
        assert (layout.mirror_skill / "empty.md").exists()
        assert service.committed[0]["recall_files"][0]["name"] == "empty"
        await commit(layout)
        assert service.committed[1]["recall_files"] == []


async def test_missing_local_memory_does_not_submit_a_clear(rig, monkeypatch) -> None:
    import memu.hosts.bridging.pipeline as pipeline

    source, layout, service = rig
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _key, fallback: fallback)
    await prepare(source, layout, verify_command="x verify-resources")
    path = layout.memory / "note.md"
    path.write_text("---\nname: note\n---\nremember this", encoding="utf-8")
    await commit(layout)
    (layout.mirror_memory / "note.md").unlink()
    await commit(layout)
    assert service.committed[1]["recall_files"] == []


async def test_bare_prepare_leaves_the_promoted_cursor_untouched(rig) -> None:
    source, layout, _ = rig

    n = await prepare(source, layout, verify_command="x verify-resources")

    assert n == 1
    assert not layout.session_manifest.exists(), "prepare must not advance the durable cursor"
    assert layout.session_manifest_pending.exists(), "the advanced cursor is staged, not promoted"


async def test_repeated_prepare_reoffers_the_same_sessions(rig) -> None:
    source, layout, _ = rig

    first = await prepare(source, layout, verify_command="x verify-resources")
    second = await prepare(source, layout, verify_command="x verify-resources")

    assert (first, second) == (1, 1), "an uncommitted batch must stay selectable"


@pytest.mark.parametrize("second", ["prepared", "failed"])
async def test_commit_only_promotes_its_own_session_cursor(rig, monkeypatch, second) -> None:
    from unittest.mock import AsyncMock

    source, layout, service = rig
    await prepare(source, layout, verify_command="verify")
    first = layout.active_run_id()
    assert first is not None
    with (source.root() / "s1.jsonl").open("a") as log:
        log.write('{"role":"user","content":"later"}\n')

    if second == "failed":
        with monkeypatch.context() as patch:
            patch.setattr(service, "list_all_recall_files", AsyncMock(side_effect=RuntimeError("offline")))
            with pytest.raises(RuntimeError, match="offline"):
                await prepare(source, layout, verify_command="verify")
    else:
        await prepare(source, layout, verify_command="verify")

    await commit(layout, run_id=first)
    assert json.loads(layout.session_manifest.read_text())["s1.jsonl"]["lines"] == 2
    assert await prepare(source, layout, verify_command="verify") == 1
    assert (layout.sessions / "1.jsonl").read_text().splitlines() == ['{"role":"user","content":"later"}']


@pytest.mark.parametrize("newest_first", [False, True])
async def test_overlapping_commits_keep_the_furthest_committed_cursor(rig, newest_first) -> None:
    source, layout, _ = rig
    await prepare(source, layout, verify_command="verify")
    first = layout.active_run_id()
    with (source.root() / "s1.jsonl").open("a") as log:
        log.write('{"role":"user","content":"later"}\n')
    await prepare(source, layout, verify_command="verify")
    second = layout.active_run_id()
    assert first and second and first != second

    earlier, later = (second, first) if newest_first else (first, second)
    await commit(layout, run_id=earlier)
    assert layout.with_run(later).session_manifest_pending.exists()
    await commit(layout, run_id=later)
    assert json.loads(layout.session_manifest.read_text())["s1.jsonl"]["lines"] == 3
    assert await prepare(source, layout, verify_command="verify") == 0


async def test_committing_disjoint_runs_preserves_both_sessions(rig) -> None:
    source, layout, _ = rig
    await prepare(source, layout, verify_command="verify")
    first = layout.active_run_id()
    assert first is not None
    (source.root() / "s2.jsonl").write_text('{"role":"user","content":"new session"}\n')
    await prepare(source, layout, verify_command="verify", skip_sessions={"s1"})
    second = layout.active_run_id()
    assert second is not None

    await commit(layout, run_id=second)
    assert set(json.loads(layout.session_manifest.read_text())) == {"s2.jsonl"}
    await commit(layout, run_id=first)
    assert set(json.loads(layout.session_manifest.read_text())) == {"s1.jsonl", "s2.jsonl"}


async def test_older_commit_cannot_replace_a_shorter_rewritten_transcript(rig, monkeypatch) -> None:
    from memu.hosts.base import TranscriptRead

    source, layout, _ = rig
    await prepare(source, layout, verify_command="verify")
    first = layout.active_run_id()
    assert first is not None
    cursor = {"container": "sqlite", "generation": "rewritten", "lines": 1}
    monkeypatch.setattr(source, "read_incremental", lambda *_: TranscriptRead(["new"], 0, cursor))
    await prepare(source, layout, verify_command="verify")
    second = layout.active_run_id()
    assert second is not None
    await commit(layout, run_id=second)
    await commit(layout, run_id=first)
    assert json.loads(layout.session_manifest.read_text())["s1.jsonl"] == {**cursor, "last_timestamp": None}


@pytest.mark.parametrize("stop", ["budget", "complete", "rewrite"])
async def test_streaming_progress_interleaved_with_manual_prepare(rig, monkeypatch, stop) -> None:
    from memu.app.memorize.batching import plan_worker_batches
    from memu.hosts.base import TranscriptRead
    from memu.hosts.bridging.pipeline import commit_batch, prepare_run

    source, layout, _ = rig
    messages = [json.dumps({"role": "user", "content": str(i) + "x" * 9000}) for i in range(6)]
    cursor = {"container": "sqlite", "generation": "1", "lines": 6}
    monkeypatch.setattr(source, "read_incremental", lambda *_: TranscriptRead(messages, 0, cursor))
    count, auto = await prepare_run(source, layout, verify_command="verify")
    ws = layout.run_workspace(auto)
    first, last = plan_worker_batches(ws.sessions, ws.jobs, count)
    cursor = {"container": "sqlite", "generation": "2", "lines": 3}
    messages = messages[:3]
    _, manual = await prepare_run(source, layout, verify_command="verify")
    pending = layout.with_run(manual).session_manifest_pending
    snapshot = pending.read_bytes()
    await commit_batch(
        layout,
        run_id=auto,
        batch=first,
        num_outputs=count,
        is_final_batch=False,
        finalize_incomplete_run=stop == "budget",
    )
    assert pending.read_bytes() == snapshot
    assert layout.active_run_id() == manual
    current = json.loads(layout.session_manifest.read_text())["s1.jsonl"]
    assert (current["generation"], current["lines"]) == ("1", 3)
    if stop == "rewrite":
        # Prepare after batch one so the rewrite has a matching baseline.
        _, newer = await prepare_run(source, layout, verify_command="verify")
        await commit(layout, run_id=newer)
    if stop != "budget":
        await commit_batch(layout, run_id=auto, batch=last, num_outputs=count, is_final_batch=True)
    assert not ws.base.exists()
    assert pending.read_bytes() == snapshot
    current = json.loads(layout.session_manifest.read_text())["s1.jsonl"]
    expected = {"rewrite": ("2", 3), "complete": ("1", 6), "budget": ("1", 3)}
    assert (current["generation"], current["lines"]) == expected[stop]


async def test_promotion_failure_preserves_working_files(rig, monkeypatch) -> None:
    from memu.hosts.bridging import transcripts

    source, layout, _ = rig
    await prepare(source, layout, verify_command="verify")

    def fail_save(*_args):
        raise OSError("save failed")  # noqa: TRY003

    monkeypatch.setattr(transcripts, "_atomic_write_json", fail_save)
    with pytest.raises(RuntimeError, match=r"save failed.*do not resubmit"):
        await commit(layout)
    assert layout.session_manifest_pending.is_file()
    assert (layout.sessions / "1.jsonl").is_file()
    assert (layout.jobs / "1.txt").is_file()
    with pytest.raises(RuntimeError, match="do not resubmit"):
        await commit(layout)


async def test_commit_promotes_the_cursor_exactly_once(rig) -> None:
    source, layout, _ = rig

    await prepare(source, layout, verify_command="x verify-resources")
    await commit(layout)

    assert layout.session_manifest.exists()
    assert not layout.session_manifest_pending.exists()
    assert json.loads(layout.session_manifest.read_text())["s1.jsonl"]["lines"] == 2

    assert await prepare(source, layout, verify_command="x verify-resources") == 0, "after promotion the batch is spent"


async def test_files_from_a_died_run_stay_committable(rig) -> None:
    """The crash scenario: run 1 prepares and writes a memory file but never
    commits; run 2's prepare must not absorb that file into the baseline, and
    run 2's commit must submit it."""
    source, layout, service = rig

    await prepare(source, layout, verify_command="x verify-resources")
    layout.memory.mkdir(parents=True, exist_ok=True)
    (layout.memory / "orphan.md").write_text("---\nname: orphan\n---\nmined but never committed\n")
    # run 1 dies here — no commit

    await prepare(source, layout, verify_command="x verify-resources")  # run 2
    await commit(layout)

    submitted = [f["name"] for f in service.committed[0]["recall_files"]]
    assert "orphan" in submitted


async def test_commit_clears_this_runs_working_files(rig) -> None:
    """A durable commit wipes the ephemeral working dirs, so the next run's
    LEFTOVERS step re-processes nothing that was already committed."""
    source, layout, service = rig

    await prepare(source, layout, verify_command="x verify-resources")
    assert list(layout.jobs.glob("*.txt")), "prepare should have written job files"
    assert list(layout.sessions.glob("*.jsonl")), "prepare should have written session slices"
    layout.resource_log.write_text("/project/notes.md\n", encoding="utf-8")
    layout.resources.write_text("---\npath: /project/notes.md\ndescription: Project notes\n---\n", encoding="utf-8")

    await commit(layout)

    assert service.committed[-1]["resource"] == [{"path": "/project/notes.md", "description": "Project notes"}]
    assert list(layout.jobs.glob("*.txt")) == [], "commit must clear the job instructions"
    assert list(layout.sessions.glob("*.jsonl")) == [], "commit must clear the session slices"
    assert not layout.resource_log.exists(), "commit must clear the touched-file log"
    assert not layout.resources.exists(), "commit must clear the submitted resource list"

    await commit(layout)
    assert service.committed[-1]["resource"] == []


async def test_prepare_skips_the_resource_job_when_no_new_sessions(rig) -> None:
    """No sessions means no skill jobs to populate the touched-file log, so the
    resource-describe job has nothing to do and is not written at all."""
    source, layout, service = rig

    await prepare(source, layout, verify_command="x verify-resources")
    await commit(layout)  # spend the batch
    # Older versions can leave the previous run's already-submitted list behind.
    layout.resources.write_text("---\npath: /project/notes.md\ndescription: Old notes\n---\n", encoding="utf-8")

    n = await prepare(source, layout, verify_command="x verify-resources")

    assert n == 0
    assert list(layout.jobs.glob("*.txt")) == [], "a no-new-session prepare writes no jobs at all"
    await commit(layout)
    assert service.committed[-1]["resource"] == []


async def test_failed_resource_commit_keeps_list_for_retry(rig, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    source, layout, service = rig
    await prepare(source, layout, verify_command="x verify-resources")
    contents = "---\npath: /project/notes.md\ndescription: Project notes\n---\n"
    layout.resources.write_text(contents, encoding="utf-8")

    with monkeypatch.context() as patch:
        patch.setattr(service, "commit_results", AsyncMock(side_effect=RuntimeError("backend failed")))
        with pytest.raises(RuntimeError, match="backend failed"):
            await commit(layout)

    assert layout.resources.read_text(encoding="utf-8") == contents
    assert layout.session_manifest_pending.exists()
    await commit(layout)
    assert service.committed[-1]["resource"] == [{"path": "/project/notes.md", "description": "Project notes"}]
    assert not layout.resources.exists()


async def test_snapshot_is_retaken_at_commit_so_reruns_are_clean(rig) -> None:
    source, layout, service = rig

    await prepare(source, layout, verify_command="x verify-resources")
    layout.memory.mkdir(parents=True, exist_ok=True)
    (layout.memory / "note.md").write_text("---\nname: note\n---\nv1\n")
    await commit(layout)

    await commit(layout)  # nothing changed since the last commit

    assert [f["name"] for f in service.committed[0]["recall_files"]] == ["note"]
    assert service.committed[1]["recall_files"] == [], "the post-commit snapshot must absorb committed work"
