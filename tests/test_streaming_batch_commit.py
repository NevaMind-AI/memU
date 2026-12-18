"""Dynamic batch planning and per-batch streaming micro-commit tests."""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest

from memu.app.memorize.batching import (
    plan_worker_batches,
)
from memu.app.memorize.instructions import prepare_instruction_jobs
from memu.hosts import host_cli
from memu.hosts.bridging import Layout, pipeline
from memu.hosts.host_cli import DEFAULT_BATCH_WALL_BUDGET_SECONDS, batch_wall_budget_seconds
from memu.hosts.pi import cli as pi_cli


def _pi_user(text: str) -> str:
    return json.dumps({
        "type": "message",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    })


def test_plan_worker_batches_coalesces_small_and_isolates_split_or_large(tmp_path: pathlib.Path) -> None:
    sessions = tmp_path / "sessions"
    jobs = tmp_path / "jobs"
    sessions.mkdir()
    jobs.mkdir()

    # 5 outputs: #1 small, #2 small, #3 split, #4 small, #5 small
    # resource job = 2*5 + 1 = 11.txt
    for idx in range(1, 12):
        (jobs / f"{idx}.txt").write_text(f"job {idx}", encoding="utf-8")

    meta = {
        "1": [{"key": "s1.jsonl", "part": "1/1", "memory_bytes": 1000, "skill_bytes": 1500, "cursor": {"lines": 2}}],
        "2": [{"key": "s2.jsonl", "part": "1/1", "memory_bytes": 1200, "skill_bytes": 1800, "cursor": {"lines": 3}}],
        "3": [
            {
                "key": "big.jsonl",
                "part": "1/2",
                "memory_bytes": 4000,
                "skill_bytes": 5000,
                "partial": True,
                "cursor": {"lines": 20, "partial": True},
            }
        ],
        "4": [{"key": "s4.jsonl", "part": "1/1", "memory_bytes": 800, "skill_bytes": 900, "cursor": {"lines": 1}}],
        "5": [{"key": "s5.jsonl", "part": "1/1", "memory_bytes": 30000, "skill_bytes": 0, "cursor": {"lines": 5}}],
    }
    (sessions / ".windows.json").write_text(json.dumps(meta), encoding="utf-8")

    batches = plan_worker_batches(sessions, jobs, 5)
    assert [b.output_indices for b in batches] == [(1, 2), (3,), (4,), (5,)]
    assert [b.is_isolated for b in batches] == [False, True, False, True]
    assert batches[0].job_files == ("1.txt", "2.txt", "6.txt", "7.txt", "11.txt")
    assert batches[1].job_files == ("3.txt", "8.txt", "11.txt")
    assert batches[2].job_files == ("4.txt", "9.txt", "11.txt")
    assert batches[3].job_files == ("5.txt", "10.txt", "11.txt")


def test_plan_worker_batches_falls_back_to_file_sizes_without_metadata(tmp_path: pathlib.Path) -> None:
    sessions = tmp_path / "sessions"
    jobs = tmp_path / "jobs"
    sessions.mkdir()
    jobs.mkdir()
    (sessions / "1.jsonl").write_text("a" * 500, encoding="utf-8")
    (sessions / "2.jsonl").write_text("b" * 30_000, encoding="utf-8")
    for idx in range(1, 6):
        (jobs / f"{idx}.txt").write_text("x", encoding="utf-8")

    batches = plan_worker_batches(sessions, jobs, 2)
    assert [b.output_indices for b in batches] == [(1,), (2,)]
    assert batches[0].is_isolated is False
    assert batches[1].is_isolated is True


def test_batch_wall_budget_seconds_parses_and_rejects_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEMU_MEMORIZE_BATCH_BUDGET_SECONDS", raising=False)
    assert batch_wall_budget_seconds() == float(DEFAULT_BATCH_WALL_BUDGET_SECONDS)
    for bad in ("not-a-num", "-10", "0", "nan", "inf"):
        monkeypatch.setenv("MEMU_MEMORIZE_BATCH_BUDGET_SECONDS", bad)
        assert batch_wall_budget_seconds() == float(DEFAULT_BATCH_WALL_BUDGET_SECONDS)
    monkeypatch.setenv("MEMU_MEMORIZE_BATCH_BUDGET_SECONDS", "42.5")
    assert batch_wall_budget_seconds() == 42.5


@pytest.mark.parametrize("failure", ["worker", "commit"])
@pytest.mark.parametrize(
    ("turns", "failed_batch", "explicit_first"), [(3, 1, False), (3, 1, True), (6, 1, False), (6, 2, False)]
)
def test_streaming_micro_commit_persists_before_crash_and_refreshes_next_index(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    turns: int,
    failed_batch: int,
    explicit_first: bool,
) -> None:
    sessions = tmp_path / "source"
    sessions.mkdir()
    session_file = sessions / "2026_long.jsonl"
    lines = [_pi_user(f"turn-{idx} durable preference {idx}: " + ("X" * 9000)) for idx in range(turns)]
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    base = tmp_path / "base"
    layout = Layout.default("pi", base)
    monkeypatch.setenv("PI_SESSION_ID", "fg-id")
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setattr(host_cli, "_refresh_retrieval", lambda _: None)
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)
    monkeypatch.setattr(host_cli.events, "record", lambda *_a, **_k: None)
    monkeypatch.setattr(host_cli.events, "record_outcome", lambda *_a, **_k: None)

    store: list[dict[str, Any]] = []

    submitted: list[dict[str, Any]] = []
    retry = False

    class Backend:
        async def list_all_recall_files(self, **_k: Any) -> dict[str, Any]:
            return {"recall_files": list(store), "next_cursor": None}

        async def commit_results(self, **kwargs: Any) -> dict[str, Any]:
            submitted.append(kwargs)
            if not retry and failure == "commit" and len(submitted) == failed_batch:
                raise RuntimeError("backend failed")  # noqa: TRY003
            store.extend(kwargs["recall_files"])
            return {"recall_files": kwargs["recall_files"], "resources": kwargs["resource"]}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", Backend)
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)

    from memu.hosts.hooks import admission

    adm_clock = [36_000.0]
    monkeypatch.setattr(admission.time, "time", lambda: adm_clock[0])

    calls: list[dict[str, Any]] = []

    def fake_run_agent(
        _agent: Any, run_layout: Any, *, executable: str = "", stream_output: Any = None, prompt: str | None = None
    ) -> None:
        del executable, stream_output
        step = len(store) + 1
        if not retry:
            assert (prompt is None) == (turns == 3)
        if retry and len(calls) == failed_batch:
            first = (run_layout.sessions / "1.jsonl").read_text(encoding="utf-8")
            assert f"turn-{3 * (failed_batch - 1)} " in first
            assert ("turn-0 " in first) == (failed_batch == 1)
        job1_text = (
            (run_layout.jobs / "2.txt").read_text(encoding="utf-8") if (run_layout.jobs / "2.txt").is_file() else ""
        )
        calls.append({"step": step, "prompt": prompt or "", "committed_so_far": len(store), "job2": job1_text})
        name = f"pref-batch{step}"
        (run_layout.memory / f"{name}.md").write_text(
            f"---\nname: {name}\ndescription: batch pref\n---\nUser likes batch {step}.\n", encoding="utf-8"
        )
        run_layout.resources.write_text(f"---\npath: /batch{step}\ndescription: Notes\n---\n", encoding="utf-8")
        if not retry and step == failed_batch and failure == "worker":
            raise RuntimeError("worker failed")  # noqa: TRY003

    monkeypatch.setattr(host_cli.hooks, "run_agent", fake_run_agent)
    args = ["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "pi"]

    assert pi_cli.main(args) == 1
    assert len(calls) == failed_batch
    run_id = layout.active_run_id()
    assert run_id is not None
    assert (layout.memory / f"pref-batch{failed_batch}.md").is_file()
    assert layout.resources.is_file()
    key = "2026_long.jsonl"
    if failed_batch == 2:
        assert calls[1]["committed_so_far"] == 1
        assert "pref-batch1" in calls[1]["job2"]
        assert (layout.mirror_memory / "pref-batch1.md").is_file()
        cursor = json.loads(layout.session_manifest.read_text(encoding="utf-8"))[key]
        assert cursor["lines"] == 3
        assert cursor["partial"] is True
    else:
        assert not layout.session_manifest.exists()

    before = layout.session_manifest.read_bytes() if layout.session_manifest.exists() else None
    attempts = len(submitted)
    retry = True
    explicit = ["--run-id", run_id]
    for flags in (explicit, []) if explicit_first else ([], explicit):
        rc = pi_cli.main(["commit", "--base-dir", str(base), *flags])
        assert len(submitted) == attempts
        assert rc != 0
        assert (layout.session_manifest.read_bytes() if layout.session_manifest.exists() else None) == before

    assert not layout.session_manifest_pending.exists()
    assert layout.run_workspace(run_id).streaming_marker.is_file()
    # A fresh manual run can commit alongside the failed workspace without consuming it.
    other = tmp_path / "other"
    other.mkdir()
    (other / "manual.jsonl").write_text(_pi_user("manual") + "\n", encoding="utf-8")
    assert pi_cli.main(["prepare", "--base-dir", str(base), "--session-dir", str(other)]) == 0
    manual_id = layout.active_run_id()
    assert manual_id and manual_id != run_id
    pending = layout.session_manifest_pending
    snapshot = pending.read_bytes()
    assert pi_cli.main(["commit", "--base-dir", str(base), "--run-id", run_id]) != 0
    assert pending.read_bytes() == snapshot
    layout.resources.write_text("---\npath: /manual\ndescription: Manual\n---\n", encoding="utf-8")
    flags = ["--run-id", manual_id] if failure == "worker" else []
    assert pi_cli.main(["commit", "--base-dir", str(base), *flags]) == 0
    assert len(submitted) == attempts + 1
    assert submitted[-1]["recall_files"] == []
    assert [r["path"] for r in submitted[-1]["resource"]] == ["/manual"]
    assert layout.run_workspace(run_id).resources.is_file()
    manual_manifest = json.loads(layout.session_manifest.read_text(encoding="utf-8"))
    assert manual_manifest.pop("manual.jsonl")["lines"] == 1
    assert manual_manifest == (json.loads(before) if before else {})

    adm_clock[0] += 1800.0
    before_retry = len(submitted)
    assert pi_cli.main(args) == 0
    assert len(submitted) - before_retry == turns // 3 - (failed_batch - 1)
    assert [f["name"] for f in store] == ["pref-batch1", "pref-batch2"][: turns // 3]
    final_manifest = json.loads(layout.session_manifest.read_text(encoding="utf-8"))
    assert final_manifest["manual.jsonl"]["lines"] == 1
    assert final_manifest[key]["lines"] == turns
    assert "partial" not in final_manifest[key]
    assert not layout.session_manifest_pending.exists()


def test_wall_budget_halt_keeps_completed_batches_and_defers_remaining(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = tmp_path / "source"
    sessions.mkdir()
    lines = [_pi_user(f"turn-{idx} topic: " + ("Y" * 9000)) for idx in range(6)]
    (sessions / "2026_long.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    base = tmp_path / "base"
    layout = Layout.default("pi", base)
    monkeypatch.setenv("PI_SESSION_ID", "fg-id")
    monkeypatch.delenv("MEMU_BRIDGING_RUN", raising=False)
    monkeypatch.setenv("MEMU_MEMORIZE_BATCH_BUDGET_SECONDS", "5")
    monkeypatch.setattr(host_cli, "_refresh_retrieval", lambda _: None)
    monkeypatch.setattr(host_cli.events, "flush", lambda: None)
    monkeypatch.setattr(host_cli.events, "record", lambda *_a, **_k: None)
    monkeypatch.setattr(host_cli.events, "record_outcome", lambda *_a, **_k: None)

    store: list[dict[str, Any]] = []

    class Backend:
        async def list_all_recall_files(self, **_k: Any) -> dict[str, Any]:
            return {"recall_files": list(store), "next_cursor": None}

        async def commit_results(self, **kwargs: Any) -> dict[str, Any]:
            for rf in kwargs.get("recall_files", []):
                store.append(dict(rf))
            return {"recall_files": kwargs.get("recall_files", []), "resources": kwargs.get("resource", [])}

    monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", Backend)
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _k, fallback: fallback)

    from memu.hosts.hooks import admission

    adm_clock = [36_000.0]
    monkeypatch.setattr(admission.time, "time", lambda: adm_clock[0])

    clock = [100.0]
    monkeypatch.setattr(host_cli.time, "monotonic", lambda: clock[0])
    ran_batches: list[str] = []

    def fake_run_agent(
        _agent: Any, run_layout: Any, *, executable: str = "", stream_output: Any = None, prompt: str | None = None
    ) -> None:
        del executable, stream_output
        ran_batches.append(prompt or "")
        # Advance clock past the 5s budget on the first batch
        clock[0] += 10.0
        (run_layout.memory / f"batch-{len(ran_batches)}.md").write_text(
            f"---\nname: batch-{len(ran_batches)}\ndescription: test\n---\nbody {len(ran_batches)}\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(host_cli.hooks, "run_agent", fake_run_agent)
    args = ["hook-run", "--base-dir", str(base), "--session-dir", str(sessions), "--agent", "pi"]

    # First run halts cleanly after batch 1 because wall budget was exceeded
    assert pi_cli.main(args) == 0
    assert len(ran_batches) == 1
    assert [f["name"] for f in store] == ["batch-1"]
    assert not layout.session_manifest_pending.exists()
    manifest1 = json.loads(layout.session_manifest.read_text(encoding="utf-8"))
    assert manifest1["2026_long.jsonl"]["partial"] is True

    # Reset wall clock budget and advance past cooldown for second run: remaining batch runs & finishes
    adm_clock[0] += 1800.0
    monkeypatch.setenv("MEMU_MEMORIZE_BATCH_BUDGET_SECONDS", "600")
    assert pi_cli.main(args) == 0
    assert len(ran_batches) == 2
    assert [f["name"] for f in store] == ["batch-1", "batch-2"]
    manifest2 = json.loads(layout.session_manifest.read_text(encoding="utf-8"))
    assert manifest2["2026_long.jsonl"]["lines"] == 6
    assert "partial" not in manifest2["2026_long.jsonl"]


def test_refresh_memory_job_indexes_updates_remaining_job_files_in_place(tmp_path: pathlib.Path) -> None:
    from memu.app.memorize.instructions import refresh_memory_job_indexes

    jobs = tmp_path / "jobs"
    sessions = tmp_path / "sessions"
    read_mem = tmp_path / "mirror" / "memory"
    write_mem = tmp_path / "run" / "memory"
    read_mem.mkdir(parents=True)
    write_mem.mkdir(parents=True)

    prepare_instruction_jobs(
        jobs,
        sessions,
        write_mem,
        tmp_path / "run" / "skill",
        tmp_path / "rlog",
        2,
        read_memory_dir=read_mem,
        read_skill_dir=tmp_path / "mirror-skill",
    )
    assert "(no existing memory files yet" in (jobs / "2.txt").read_text(encoding="utf-8")

    (read_mem / "proj-new-fact.md").write_text(
        "---\nname: proj-new-fact\ndescription: newly committed\n---\nImportant fact.\n",
        encoding="utf-8",
    )
    refresh_memory_job_indexes(jobs, read_mem, write_mem, indices=(2,))
    updated = (jobs / "2.txt").read_text(encoding="utf-8")
    assert "proj-new-fact.md" in updated
    assert "newly committed" in updated
    assert "## Empty memory submissions" in updated


def test_claude_stream_agent_rotates_session_id_across_streaming_batches(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from memu.hosts.bridging import self_sessions
    from memu.hosts.claude_code import memorize_hook as claude_hook

    layout = Layout.default("claude-code", tmp_path)
    monkeypatch.setenv(claude_hook.SESSION_ENV, "fg-session")
    seen_ids: list[str] = []

    def fake_worker_stream(argv: list[str], *_a: Any, env: dict[str, str], **_k: Any) -> None:
        idx = argv.index("--session-id") + 1
        sid = argv[idx]
        assert env[claude_hook.SESSION_ENV] == sid
        seen_ids.append(sid)

    monkeypatch.setattr(claude_hook.worker, "stream_agent", fake_worker_stream)
    with claude_hook.memorize_run(layout) as admitted:
        assert admitted
        claude_hook.stream_agent(["claude", "-p"], layout, "batch 1", 60)
        claude_hook.stream_agent(["claude", "-p"], layout, "batch 2", 60)

    assert len(seen_ids) == 2
    assert seen_ids[0] != seen_ids[1]
    assert set(self_sessions.load(layout.self_sessions)) >= set(seen_ids)
