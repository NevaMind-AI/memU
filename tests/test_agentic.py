"""End-to-end tests for the three agentic entry points.

``commit_results`` -> ``list_all_recall_files`` -> ``progressive_retrieve``
against the inmemory and sqlite backends, with a fake embedding client so no
network is involved. This is the service's whole public surface.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from memu.app import MemoryService
from memu.app.memorize import lifecycle
from memu.app.memorize.input import MemorizeInput, MessageInput
from memu.hosts.base import RecordKind, TranscriptSource
from memu.hosts.bridging import Layout, pipeline
from memu.hosts.bridging.manifest import diff_tracked


class FakeEmbeddingClient:
    """Deterministic embeddings: similar strings share a prefix dimension.

    Returns ``(vectors, raw_response)`` like every real client
    (:class:`memu.embedding.base.EmbeddingClient`) — a fake returning a bare
    list is exactly what let the tuple-consumption bug (#499) through.
    """

    embed_model = "fake"

    async def embed(self, inputs: list[str]) -> tuple[list[list[float]], None]:
        vectors = []
        for text in inputs:
            lowered = text.lower()
            vectors.append([
                1.0 if "coffee" in lowered else 0.0,
                1.0 if "deploy" in lowered else 0.0,
                1.0 if "notes" in lowered else 0.0,
                float(len(lowered) % 5) / 10.0,
            ])
        return vectors, None


def make_service(database_config: dict[str, Any]) -> MemoryService:
    service = MemoryService(database_config=database_config)
    fake = FakeEmbeddingClient()
    service._embedding_pool._cache["default"] = fake
    service._embedding_pool._cache["embedding"] = fake
    return service


@pytest.fixture(params=["inmemory", "sqlite"])
def service(request: pytest.FixtureRequest, tmp_path: Any) -> MemoryService:
    if request.param == "inmemory":
        return make_service({"metadata_store": {"provider": "inmemory"}})
    return make_service({"metadata_store": {"provider": "sqlite", "dsn": f"sqlite:///{tmp_path}/memu.sqlite3"}})


async def _seed(service: MemoryService) -> dict[str, Any]:
    return await service.commit_results(
        recall_files=[
            {"name": "Profile", "track": "memory", "description": "who the user is", "content": "# P\nlikes coffee"},
            {"name": "deploy-checklist", "track": "skill", "description": "how to deploy", "content": "step 1"},
        ],
        resource=[{"path": "/workspace/notes.md", "description": "meeting notes"}],
    )


async def test_commit_then_list_covers_both_tracks(service: MemoryService) -> None:
    result = await _seed(service)
    assert len(result["recall_files"]) == 2
    assert len(result["resources"]) == 1
    # Embeddings never leak out of the persistence API.
    assert all("embedding" not in f for f in result["recall_files"])

    listed = await service.list_all_recall_files()
    by_track = sorted((f["track"], f["name"]) for f in listed["recall_files"])
    assert by_track == [("memory", "Profile"), ("skill", "deploy-checklist")]


async def test_list_all_recall_files_paginates_by_track_name_id(service: MemoryService) -> None:
    # Commit more files than the page size, spread across both tracks.
    limit = 3
    committed = await service.commit_results(
        recall_files=[
            {"name": f"m{i:02d}", "track": "memory", "description": "d", "content": f"line {i}"} for i in range(4)
        ]
        + [{"name": f"s{i:02d}", "track": "skill", "description": "d", "content": f"step {i}"} for i in range(4)],
    )
    assert len(committed["recall_files"]) == 8

    # Walk every page by following next_cursor, as prepare/CLI do.
    seen: list[tuple[str, str]] = []
    pages = 0
    cursor: str | None = None
    while True:
        page = await service.list_all_recall_files(cursor=cursor, limit=limit)
        assert len(page["recall_files"]) <= limit
        seen.extend((f["track"], f["name"]) for f in page["recall_files"])
        pages += 1
        cursor = page["next_cursor"]
        if not cursor:
            break

    # Every file exactly once (no skips/dups), in (track, name) order, and the
    # final page correctly signalled the end.
    expected = sorted([("memory", f"m{i:02d}") for i in range(4)] + [("skill", f"s{i:02d}") for i in range(4)])
    assert seen == expected
    assert pages == 3  # 8 files / page size 3 -> 3,3,2


async def test_list_all_recall_files_rejects_nonpositive_limit(service: MemoryService) -> None:
    with pytest.raises(ValueError, match="limit must be greater than zero"):
        await service.list_all_recall_files(limit=0)


@pytest.mark.parametrize("cursor", ["not-a-cursor", "WyJ0b28iLCAic2hvcnQiXQ==", "WzEsIDIsIDNd"])
async def test_list_all_recall_files_rejects_malformed_cursor(service: MemoryService, cursor: str) -> None:
    with pytest.raises(ValueError, match="invalid cursor"):
        await service.list_all_recall_files(cursor=cursor)


async def test_progressive_retrieve_ranks_all_three_layers(service: MemoryService) -> None:
    await _seed(service)
    result = await service.progressive_retrieve("coffee")

    assert next(seg["text"] for seg in result["segments"]) == "likes coffee"
    file_names = [f["name"] for f in result["files"]]
    assert file_names[0] == "Profile"
    # Committed resources land on the workspace track and are retrievable.
    assert [r["url"] for r in result["resources"]] == ["/workspace/notes.md"]


@pytest.mark.parametrize(
    "line",
    ["#1234 add a decaf coffee option", "#coffee notes", "- #1234 coffee", "####### coffee"],
)
async def test_memory_hash_prefixes_are_searchable_but_headings_are_not(service: MemoryService, line: str) -> None:
    content = f"# Notes\n##\tcoffee heading\n###### Last level\n###\n{line}"
    result = await service.commit_results(recall_files=[{"name": "notes", "content": content}])
    record = result["recall_files"][0]
    assert record["content"] == content
    stored = service.database.recall_file_segment_repo.list_segments_for_file(record["id"])
    assert [segment.text for segment in stored] == [line]

    hits = await service.progressive_retrieve("coffee")
    assert [segment["text"] for segment in hits["segments"]] == [line]
    assert [file["name"] for file in hits["files"]] == ["notes"]


async def test_recommit_updates_content_and_segments(service: MemoryService) -> None:
    await _seed(service)
    await service.commit_results(
        recall_files=[{"name": "Profile", "track": "memory", "description": "who", "content": "# P\nlikes tea"}]
    )

    listed = await service.list_all_recall_files()
    profile = next(f for f in listed["recall_files"] if f["name"] == "Profile")
    assert profile["content"] == "# P\nlikes tea"

    result = await service.progressive_retrieve("tea time")
    assert "likes coffee" not in [seg["text"] for seg in result["segments"]]


@pytest.mark.parametrize("content", ["", " \n\t"])
async def test_empty_memory_commit_preserves_identity_and_clears_segments(service: MemoryService, content: str) -> None:
    seeded = await service.commit_results(
        user={"user_id": "u1"},
        recall_files=[
            {"name": "coffee", "track": "memory", "description": "old description", "content": "coffee daily"},
            {"name": "coffee", "track": "skill", "description": "coffee skill", "content": "steps"},
        ],
    )
    await service.commit_results(
        user={"user_id": "u2"}, recall_files=[{"name": "coffee", "content": "coffee elsewhere"}]
    )
    result = await service.commit_results(
        user={"user_id": "u1"},
        recall_files=[{"name": "coffee", "track": "memory", "description": "", "content": content}],
    )
    cleared = result["recall_files"][0]
    assert cleared["id"] == seeded["recall_files"][0]["id"]
    assert cleared["content"] == ""
    assert cleared["description"] == "old description"
    assert service.database.recall_file_segment_repo.list_segments_for_file(cleared["id"]) == []
    hits = await service.progressive_retrieve("coffee", where={"user_id": "u1"})
    assert cleared["id"] not in [file["id"] for file in hits["files"]]
    assert [file["track"] for file in hits["files"]] == ["skill"]
    other = await service.list_all_recall_files(where={"user_id": "u2"})
    assert other["recall_files"][0]["content"] == "coffee elsewhere"


async def test_cleanup_failure_retry_cannot_overwrite_a_later_commit(
    service: MemoryService, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lifecycle.templates, "resolve", lambda _name, embedded: embedded)
    workspace = lifecycle.MemorizeWorkspace(tmp_path / "run-a")
    session = MemorizeInput(items=[MessageInput(role="user", content="I use Rust")])
    await lifecycle.prepare_memorize(session, workspace, service, verify_command="memu verify")
    workspace.memory.mkdir(exist_ok=True)
    (workspace.memory / "language.md").write_text("---\nname: language\n---\nRust", encoding="utf-8")

    def fail_snapshot(*_args: Any) -> None:
        msg = "injected cleanup failure"
        raise PermissionError(msg)

    with monkeypatch.context() as patch:
        patch.setattr(lifecycle, "snapshot_tracked", fail_snapshot)
        with pytest.raises(RuntimeError, match="committed, but cleanup failed"):
            await lifecycle.commit_memorize(workspace, service)

    # An independent run updates the same authoritative record after A succeeded.
    await service.commit_results(recall_files=[{"name": "language", "track": "memory", "content": "Go"}])
    with pytest.raises(RuntimeError, match="already committed"):
        await lifecycle.commit_memorize(workspace, service)
    listed = await service.list_all_recall_files()
    assert next(file for file in listed["recall_files"] if file["name"] == "language")["content"] == "Go"


class CountingEmbeddingClient(FakeEmbeddingClient):
    """Wraps the fake to count ``embed`` calls, so tests can assert re-embeds."""

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, inputs: list[str]) -> tuple[list[list[float]], None]:
        self.calls += 1
        return await super().embed(inputs)


async def test_recommit_reembeds_description_only_when_changed(service: MemoryService) -> None:
    counter = CountingEmbeddingClient()
    service._embedding_pool._cache["default"] = counter
    service._embedding_pool._cache["embedding"] = counter

    file = {"name": "Profile", "track": "memory", "description": "who the user is", "content": "# P\nlikes coffee"}
    await service.commit_results(recall_files=[file])

    # Recommit with identical description and content: nothing needs embedding.
    counter.calls = 0
    await service.commit_results(recall_files=[dict(file)])
    assert counter.calls == 0

    # Recommit with a changed description: the file-level vector is refreshed exactly once
    # (memory segments are per content line, so the unchanged content stays put).
    counter.calls = 0
    await service.commit_results(recall_files=[{**file, "description": "the user profile"}])
    assert counter.calls == 1

    listed = await service.list_all_recall_files()
    profile = next(f for f in listed["recall_files"] if f["name"] == "Profile")
    assert profile["description"] == "the user profile"


async def test_recommit_updates_skill_description_and_segment(service: MemoryService) -> None:
    file = {"name": "deploy-checklist", "track": "skill", "description": "how to deploy", "content": "step 1"}
    await service.commit_results(recall_files=[file])
    await service.commit_results(recall_files=[{**file, "description": "deploy the app"}])

    listed = await service.list_all_recall_files()
    skill = next(f for f in listed["recall_files"] if f["name"] == "deploy-checklist")
    assert skill["description"] == "deploy the app"

    # The skill's single segment is ``name: ...\ndescription: ...``, so it re-embeds too.
    result = await service.progressive_retrieve("deploy")
    seg_texts = [seg["text"] for seg in result["segments"]]
    assert "name: deploy-checklist\ndescription: deploy the app" in seg_texts
    assert "name: deploy-checklist\ndescription: how to deploy" not in seg_texts


class EmbeddingProviderDown(RuntimeError):
    """What a rate limit or a dead provider looks like to ``commit_results``."""


class FailingEmbeddingClient(FakeEmbeddingClient):
    """Fails the way a rate-limited or unreachable provider does."""

    def __init__(self, *, fail_on_call: int = 1) -> None:
        self.calls = 0
        self._fail_on_call = fail_on_call

    async def embed(self, inputs: list[str]) -> tuple[list[list[float]], None]:
        self.calls += 1
        if self.calls == self._fail_on_call:
            raise EmbeddingProviderDown
        return await super().embed(inputs)


async def test_failed_embedding_leaves_the_store_untouched(service: MemoryService) -> None:
    """A commit that cannot embed must write nothing — not even the items before the failure.

    Each repo call commits its own transaction, so a write reached before the
    failing embed would be permanent. This is the guarantee that makes a failed
    commit safe to simply retry.
    """
    await _seed(service)
    before = await service.list_all_recall_files()
    baseline = await service.progressive_retrieve("coffee")

    service._embedding_pool._cache["embedding"] = FailingEmbeddingClient()
    with pytest.raises(EmbeddingProviderDown):
        await service.commit_results(
            recall_files=[
                {"name": "Profile", "track": "memory", "description": "changed", "content": "# P\nlikes tea"},
                {"name": "brand-new", "track": "memory", "description": "new", "content": "unseen line"},
            ],
            resource=[{"path": "/workspace/notes.md", "description": "rewritten caption"}],
        )

    after = await service.list_all_recall_files()
    assert after["recall_files"] == before["recall_files"]

    # The pre-existing resource survived: its caption embed failed, and the old
    # record must not have been dropped in anticipation of a replacement.
    service._embedding_pool._cache["embedding"] = FakeEmbeddingClient()
    assert await service.progressive_retrieve("coffee") == baseline


async def test_commit_embeds_everything_in_one_batched_call(service: MemoryService) -> None:
    """Files, resources and segments share a single provider round-trip."""
    counter = CountingEmbeddingClient()
    service._embedding_pool._cache["embedding"] = counter

    await service.commit_results(
        recall_files=[
            {"name": "A", "track": "memory", "description": "d", "content": "one\ntwo"},
            {"name": "B", "track": "skill", "description": "e", "content": "step"},
        ],
        resource=[{"path": "/w/a.md", "description": "cap a"}, {"path": "/w/b.md", "description": "cap b"}],
    )
    assert counter.calls == 1


async def test_repeated_path_in_one_payload_commits_once(service: MemoryService) -> None:
    """Repeated paths retain their first position and final value in the response and store."""
    committed = await service.commit_results(
        resource=[
            {"path": "/workspace/dup.md", "description": "first"},
            {"path": "/workspace/other.md", "description": "other notes"},
            {"path": "/workspace/dup.md", "description": "second"},
        ]
    )
    assert [r["url"] for r in committed["resources"]] == ["/workspace/dup.md", "/workspace/other.md"]
    assert [r["caption"] for r in committed["resources"]] == ["second", "other notes"]

    found = await service.progressive_retrieve("second")
    by_url = {r["url"]: r for r in found["resources"]}
    assert len(by_url) == 2
    assert by_url["/workspace/dup.md"]["caption"] == "second"


async def test_resource_recommit_cleans_only_exact_url_duplicates_in_scope(service: MemoryService) -> None:
    """Legacy duplicates retain the first scoped row without merging similar URLs."""
    repo = service.database.resource_repo
    target_url = "/workspace/notes.md"
    # Seed historical duplicates directly; public commits already deduplicate them.
    for user_id, url, track in (
        ("alice", target_url, "legacy"),
        ("bob", target_url, "workspace"),
        ("alice", target_url, "workspace"),
        ("alice", "/workspace/notes.md.backup", "workspace"),
        ("alice", "/workspace/Notes.md", "workspace"),
    ):
        repo.create_resource(
            url=url,
            local_path=url,
            caption="original notes",
            embedding=[0.0, 0.0, 1.0, 0.0],
            user_data={"user_id": user_id},
            track=track,
        )

    before = {resource_id: resource.model_dump() for resource_id, resource in repo.list_resources().items()}
    duplicates = [
        resource for resource in repo.list_resources({"user_id": "alice"}).values() if resource.url == target_url
    ]
    survivor_id = duplicates[0].id
    stale_ids = {resource.id for resource in duplicates[1:]}

    result = await service.commit_results(
        resource=[{"path": f"  {target_url}  ", "description": "updated notes"}],
        user={"user_id": "alice"},
    )

    assert len(result["resources"]) == 1
    committed = result["resources"][0]
    assert committed["id"] == survivor_id
    assert committed["created_at"] == before[survivor_id]["created_at"]
    assert committed["caption"] == "updated notes"
    assert committed["track"] == "workspace"
    after = {resource_id: resource.model_dump() for resource_id, resource in repo.list_resources().items()}
    assert set(after) == set(before) - stale_ids
    assert after[survivor_id]["caption"] == "updated notes"
    for resource_id in set(after) - {survivor_id}:
        assert after[resource_id] == before[resource_id]


async def test_recommit_updates_the_resource_row_in_place(service: MemoryService) -> None:
    """A url keeps its row across recommits, and an unchanged caption is not re-embedded.

    Delete-then-create churned the id and created_at on every commit — unlike the
    recall-file path, which updates in place — and paid the provider for a caption
    vector each time, because a recreated row has no stored vector to keep.
    """
    counter = CountingEmbeddingClient()
    service._embedding_pool._cache["embedding"] = counter

    record = {"path": "/workspace/notes.md", "description": "meeting notes"}
    original = (await service.commit_results(resource=[record]))["resources"][0]

    counter.calls = 0
    again = (await service.commit_results(resource=[dict(record)]))["resources"][0]
    assert counter.calls == 0
    assert again["id"] == original["id"]
    assert again["created_at"] == original["created_at"]

    # A changed caption is re-embedded, and lands on that same row.
    counter.calls = 0
    changed = (await service.commit_results(resource=[{**record, "description": "deploy notes"}]))["resources"][0]
    assert counter.calls == 1
    assert changed["id"] == original["id"]
    assert changed["caption"] == "deploy notes"
    found = await service.progressive_retrieve("deploy notes")
    assert [r["url"] for r in found["resources"]] == ["/workspace/notes.md"]

    # A record with no description clears the caption and its vector: the commit
    # payload is authoritative for a resource, and an unranked row cannot be recalled.
    cleared = (await service.commit_results(resource=[{"path": "/workspace/notes.md"}]))["resources"][0]
    assert cleared["id"] == original["id"]
    assert cleared["caption"] is None
    assert (await service.progressive_retrieve("deploy notes"))["resources"] == []


async def test_where_scope_filters_and_rejects_unknown_fields(service: MemoryService) -> None:
    await service.commit_results(
        recall_files=[{"name": "A", "track": "memory", "description": "d", "content": "alpha"}],
        user={"user_id": "u1"},
    )
    await service.commit_results(
        recall_files=[{"name": "B", "track": "memory", "description": "d", "content": "beta"}],
        user={"user_id": "u2"},
    )

    listed = await service.list_all_recall_files(where={"user_id": "u1"})
    assert [f["name"] for f in listed["recall_files"]] == ["A"]

    with pytest.raises(ValueError, match="Unknown filter field"):
        await service.list_all_recall_files(where={"nope": "x"})


async def test_progressive_retrieve_rejects_empty_query(service: MemoryService) -> None:
    with pytest.raises(ValueError, match="empty_query"):
        await service.progressive_retrieve("   ")


async def test_retrieve_rollup_fetches_only_hit_files(service: MemoryService) -> None:
    """Roll-up must not list the whole scoped corpus on every retrieve.

    :meth:`AgenticMixin._collect_files` needs only the :class:`RecallFile` rows
    that top segments point at, so it should issue an ``id__in`` fetch — a full
    ``list_recall_files`` read for a handful of ids is wasted work that grows
    with the store. The response surface stays identical.
    """
    await _seed(service)
    repo = service._get_database().recall_file_repo
    real_list = repo.list_recall_files
    seen: list[dict[str, Any]] = []

    def spying_list(where: Any = None) -> Any:
        seen.append(where or {})
        return real_list(where)

    repo.list_recall_files = spying_list  # type: ignore[method-assign]

    result = await service.progressive_retrieve("coffee")

    assert len(seen) == 1  # the roll-up fetch; nothing else lists files
    hit_ids = {seg["recall_file_id"] for seg in result["segments"]}
    assert set(seen[0].get("id__in", [])) == hit_ids


async def test_retrieve_rollup_short_circuits_when_no_segments(service: MemoryService) -> None:
    """No segment hits means no file fetch at all, not an empty full listing."""
    await _seed(service)
    repo = service._get_database().recall_file_repo
    real_list = repo.list_recall_files
    calls: list[dict[str, Any]] = []

    def spying_list(where: Any = None) -> Any:
        calls.append(where or {})
        return real_list(where)

    repo.list_recall_files = spying_list  # type: ignore[method-assign]
    segment_repo = service._get_database().recall_file_segment_repo

    def no_hits(query_vec: Any, top_k: int, where: Any = None) -> Any:
        return []

    segment_repo.vector_search_segments = no_hits  # type: ignore[method-assign]

    await service.progressive_retrieve("nothing matches")
    assert calls == []


async def test_sqlite_resource_commit_sees_writes_from_another_instance(tmp_path: Any) -> None:
    """Two SQLiteStore instances on the same DB file share ground truth, matching
    PostgresResourceRepo's always-fresh reads: an unfiltered ``list_resources`` must
    not shortcut to a per-instance cache once that cache is non-empty, or a sibling
    instance's later write becomes invisible and a same-url recommit duplicates it.
    """
    dsn = f"sqlite:///{tmp_path}/memu.sqlite3"
    service_a = make_service({"metadata_store": {"provider": "sqlite", "dsn": dsn}})
    service_b = make_service({"metadata_store": {"provider": "sqlite", "dsn": dsn}})

    await service_a.commit_results(resource=[{"path": "/workspace/notes.md", "description": "v1"}])
    # First unfiltered read on a fresh instance always hits the DB, so this warms
    # service_b's cache with notes.md too.
    await service_b.commit_results(resource=[{"path": "/workspace/other.md", "description": "other"}])

    await service_a.commit_results(resource=[{"path": "/workspace/extra.md", "description": "a's version"}])
    committed = await service_b.commit_results(resource=[{"path": "/workspace/extra.md", "description": "b's version"}])
    assert len(committed["resources"]) == 1

    fresh = make_service({"metadata_store": {"provider": "sqlite", "dsn": dsn}})
    rows = fresh._get_database().resource_repo.list_resources()
    matches = [r for r in rows.values() if r.url == "/workspace/extra.md"]
    assert len(matches) == 1
    assert matches[0].caption == "b's version"


@pytest.mark.parametrize("track", ["memory", "skill"])
async def test_commit_deduplicates_by_exact_trimmed_name(service: MemoryService, track: str) -> None:
    names = ["My Notes", "My_Notes", "my-notes", "My-Notes"]
    files = [{"name": name, "track": track, "content": name} for name in names]
    files.append({"name": "\tMy_Notes ", "track": track, "content": "last"})
    committed = (await service.commit_results(recall_files=files))["recall_files"]
    assert len(committed) == len(names)
    ids_by_name = {row["name"]: row["id"] for row in committed}
    assert ids_by_name.keys() == set(names)
    assert len(set(ids_by_name.values())) == len(names)

    (updated,) = (
        await service.commit_results(recall_files=[{"name": "my-notes", "track": track, "content": "changed"}])
    )["recall_files"]
    assert updated["id"] == ids_by_name["my-notes"]
    listed = (await service.list_all_recall_files())["recall_files"]
    assert len(listed) == len(names)
    assert {row["name"]: row["content"] for row in listed} == {
        "My Notes": "My Notes",
        "My_Notes": "last",
        "my-notes": "changed",
        "My-Notes": "My-Notes",
    }


@pytest.mark.parametrize("name", ["pro-alice", "personal--memory", "café-notes", "memu-pi-windows-install"])
async def test_commit_preserves_existing_name_format(service: MemoryService, name: str) -> None:
    (first,) = (await service.commit_results(recall_files=[{"name": name, "content": "original"}]))["recall_files"]
    (updated,) = (await service.commit_results(recall_files=[{"name": name, "content": "updated"}]))["recall_files"]
    assert updated["name"] == name
    assert updated["id"] == first["id"]


@pytest.mark.parametrize("name", ["../outside", r"dir\file", "a\x00b", ".", " .. "])
async def test_unsafe_name_rejects_entire_commit(service: MemoryService, name: str) -> None:
    with pytest.raises(ValueError, match="recall-file name"):
        await service.commit_results(
            recall_files=[{"name": "valid", "content": "notes"}, {"name": name, "content": "bad"}],
            resource=[{"path": "/notes", "description": "notes"}],
        )
    assert (await service.list_all_recall_files())["recall_files"] == []
    assert service._get_database().resource_repo.list_resources() == {}


@pytest.mark.parametrize("track", ["memory", "skill"])
@pytest.mark.parametrize("name", ["My_Notes", "My Notes"])
async def test_recommit_replaces_legacy_segments(service: MemoryService, track: str, name: str) -> None:
    # Seed the pre-upgrade name and searchable segment without using the current commit planner.
    db = service._get_database()
    user = {"user_id": "alice", "agent_id": "work"}
    legacy = db.recall_file_repo.get_or_create_recall_file(
        name=name, description="old notes", embedding=[0.0, 0.0, 1.0, 0.0], user_data=user, track=track
    )
    old = "old coffee notes" if track == "memory" else f"name: {name}\ndescription: old notes"
    db.recall_file_segment_repo.create_segment(
        recall_file_id=legacy.id, track=track, text=old, embedding=[1.0, 0.0, 1.0, 0.0], user_data=user
    )
    before = await service.progressive_retrieve("coffee notes", where=user)
    assert [seg["text"] for seg in before["segments"]] == [old]

    file = {"name": name, "track": track, "description": "new notes", "content": "new coffee notes"}
    expected = file["content"] if track == "memory" else f"name: {name}\ndescription: new notes"
    counter = CountingEmbeddingClient()
    service._embedding_pool._cache["embedding"] = counter
    for calls in (1, 0):  # Update, then retry the same payload.
        counter.calls = 0
        (saved,) = (await service.commit_results(recall_files=[file], user=user))["recall_files"]
        assert counter.calls == calls
        assert saved["id"] == legacy.id
        assert {key: saved[key] for key in file} == file
        assert (await service.list_all_recall_files())["recall_files"] == [saved]
        hits = await service.progressive_retrieve("coffee notes", where=user)
        assert [seg["text"] for seg in hits["segments"]] == [expected]


async def test_original_name_does_not_match_another_scope_or_track(service: MemoryService) -> None:
    scope = {"user_id": "alice", "agent_id": "work"}
    repo = service._get_database().recall_file_repo
    rows = [
        repo.get_or_create_recall_file(name="My_Notes", track=track, description="old", embedding=[], user_data=user)
        for user, track in (
            (scope, "memory"),
            (scope, "skill"),
            ({**scope, "user_id": "bob"}, "memory"),
            ({**scope, "agent_id": "home"}, "memory"),
        )
    ]
    result = await service.commit_results(recall_files=[{"name": " My_Notes ", "content": "new"}], user=scope)
    assert [file["id"] for file in result["recall_files"]] == [rows[0].id]
    listed = (await service.list_all_recall_files())["recall_files"]
    assert len(listed) == len(rows)
    assert {file["id"] for file in listed if file["content"]} == {rows[0].id}
    assert result["recall_files"][0]["content"] == "new"


@pytest.mark.parametrize("invalid", [{}, {"name": None}, {"name": ""}, {"name": " \t\n"}])
async def test_empty_name_rejects_entire_commit_before_embedding_or_writes(
    service: MemoryService, invalid: dict[str, Any]
) -> None:
    counter = CountingEmbeddingClient()
    service._embedding_pool._cache["embedding"] = counter
    with pytest.raises(ValueError, match=r"recall-file name.*empty"):
        await service.commit_results(
            recall_files=[{"name": "valid", "content": "notes"}, {**invalid, "content": "must not disappear"}],
            resource=[{"path": "/notes", "description": "notes"}],
        )
    assert counter.calls == 0
    assert (await service.list_all_recall_files())["recall_files"] == []
    assert service._get_database().resource_repo.list_resources() == {}


class _LocalTranscriptSource(TranscriptSource):
    name = "fixture"

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def root(self) -> Path:
        return self.directory

    def classify(self, record: str) -> RecordKind:
        return RecordKind.MESSAGE


@pytest.mark.parametrize("entry_point", ["bridge", "developer"])
async def test_recall_commit_ignores_non_markdown_files(
    service: MemoryService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry_point: str
) -> None:
    base = tmp_path / "mirror"
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _name, embedded: embedded)
    if entry_point == "bridge":
        layout = Layout(base=base, host="fixture")
        logs = tmp_path / "logs"
        logs.mkdir()
        (logs / "1.jsonl").write_text('{"role":"user","content":"fixture"}\n', encoding="utf-8")
        monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: service)
        await pipeline.prepare(_LocalTranscriptSource(logs), layout, verify_command="memu verify")
        manifest = layout.memory_manifest
        work_root = manifest.parent
    else:
        workspace = lifecycle.MemorizeWorkspace(base)
        (base / "memory").mkdir(parents=True)
        (base / "skill").mkdir()
        session = MemorizeInput(items=[MessageInput(role="user", content="fixture")])
        await lifecycle.prepare_memorize(session, workspace, service, verify_command="memu verify")
        manifest = workspace.manifest
        work_root = base

    image = work_root / "skill" / "pixel.png"
    image_bytes = b"\x89PNG\r\n\x1a\nupdated"
    image.write_bytes(image_bytes)
    sidecar = work_root / "memory" / ".gitkeep"
    sidecar.touch()
    note = work_root / "memory" / "notes.MD"
    note.write_text("---\nname: notes\n---\nremember this\n", encoding="utf-8")
    skill = work_root / "skill" / "checks.markdown"
    skill.write_text("---\nname: checks\n---\ncheck this\n", encoding="utf-8")

    if entry_point == "bridge":
        result = await pipeline.commit(layout)
        assert layout.session_manifest.exists()
        assert not layout.session_manifest_pending.exists()
        assert not work_root.exists()
        assert (layout.mirror_memory / "notes.md").is_file()
        assert (layout.mirror_skill / "checks.md").is_file()
    else:
        result = await lifecycle.commit_memorize(workspace, service)
        assert not workspace.active_run.exists()
        assert set(json.loads(manifest.read_text(encoding="utf-8"))) == {"memory/notes.MD", "skill/checks.markdown"}
        assert sidecar.read_bytes() == b""
        assert image.read_bytes() == image_bytes

    assert {file["name"]: file["content"] for file in result["recall_files"]} == {
        "notes": "remember this",
        "checks": "check this",
    }


@pytest.mark.parametrize("entry_point", ["bridge", "developer"])
@pytest.mark.parametrize("track", ["memory", "skill"])
@pytest.mark.parametrize("name_line", ["", "name:   \t\n"])
async def test_nameless_mirror_preserves_uncommitted_state_and_can_be_retried(
    service: MemoryService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entry_point: str,
    track: str,
    name_line: str,
) -> None:
    """Both commit entry points keep failed work retryable against the real stores."""
    monkeypatch.setattr(pipeline.templates, "resolve", lambda _name, embedded: embedded)
    monkeypatch.setattr(lifecycle.templates, "resolve", lambda _name, embedded: embedded)
    original = (
        await service.commit_results(
            recall_files=[
                {
                    "name": "notes",
                    "track": track,
                    "description": "existing notes",
                    "content": "old body",
                }
            ]
        )
    )["recall_files"][0]
    if entry_point == "bridge":
        layout = Layout(base=tmp_path / "mirror", host="fixture")
        logs = tmp_path / "logs"
        logs.mkdir()
        (logs / "1.jsonl").write_text('{"role":"user","content":"fixture"}\n', encoding="utf-8")
        monkeypatch.setattr(pipeline, "build_agentic_memory_backend_from_env", lambda: service)
        await pipeline.prepare(_LocalTranscriptSource(logs), layout, verify_command="memu verify")
        manifest = layout.memory_manifest
        pending = layout.session_manifest_pending
        pending_before = pending.read_bytes()
        layout.session_manifest.write_text("{}", encoding="utf-8")
        session_before = layout.session_manifest.read_bytes()
        jobs, inputs = layout.jobs, layout.sessions
    else:
        workspace = lifecycle.MemorizeWorkspace(tmp_path / "mirror")
        await lifecycle.prepare_memorize(
            MemorizeInput(items=[MessageInput(role="user", content="fixture")]),
            workspace,
            service,
            verify_command="memu verify",
        )
        manifest = workspace.manifest
        pending = workspace.active_run
        pending_before = pending.read_bytes()
        jobs, inputs = workspace.jobs, workspace.input

    base = manifest.parent
    changed = base / track / "notes.md"
    changed.write_text(f"---\n{name_line}description: existing notes\n---\nnew body\n", encoding="utf-8")
    valid = base / track / "aaa.md"
    valid.write_text("---\nname: aaa\n---\nnew valid file\n", encoding="utf-8")
    resources = base / "resources.md"
    resources.write_text("---\npath: /new-resource\ndescription: fixture\n---\n", encoding="utf-8")
    snapshot_before = manifest.read_bytes()
    jobs_before = {path.name: path.read_bytes() for path in jobs.iterdir()}
    inputs_before = {path.name: path.read_bytes() for path in inputs.iterdir()}

    async def commit() -> dict[str, Any]:
        if entry_point == "bridge":
            return await pipeline.commit(layout)
        return await lifecycle.commit_memorize(workspace, service)

    with pytest.raises(ValueError, match=r"notes\.md.*name"):
        await commit()
    assert manifest.read_bytes() == snapshot_before
    assert pending.read_bytes() == pending_before
    if entry_point == "bridge":
        assert layout.session_manifest.read_bytes() == session_before
    assert {path.name: path.read_bytes() for path in jobs.iterdir()} == jobs_before
    assert {path.name: path.read_bytes() for path in inputs.iterdir()} == inputs_before
    assert diff_tracked(base, ["memory", "skill"], manifest) == [valid, changed]
    assert (await service.list_all_recall_files())["recall_files"] == [original]
    assert service._get_database().resource_repo.list_resources() == {}

    changed.write_text("---\nname: notes\ndescription: existing notes\n---\nnew body\n", encoding="utf-8")
    result = await commit()
    updated = next(record for record in result["recall_files"] if record["name"] == "notes")
    assert updated["id"] == original["id"]
    assert updated["content"] == "new body"
    assert len(result["recall_files"]) == 2
    assert len(result["resources"]) == 1
    assert not pending.exists()
    if entry_point == "bridge":
        assert not base.exists()
    else:
        assert diff_tracked(base, ["memory", "skill"], manifest) == []
        assert list(jobs.iterdir()) == []
        assert list(inputs.iterdir()) == []


@pytest.mark.parametrize("track", ["memory", "skill"])
@pytest.mark.parametrize(
    ("name", "filename", "description"),
    [
        ("markdown---", "markdown---.md", "formatting rules"),
        ("markdown", "markdown.md", "The thematic break marker is ---"),
        ("My Notes", "My-Notes.md", "notes"),
    ],
)
async def test_memorize_body_edit_preserves_frontmatter_identity(
    service: MemoryService, tmp_path: Path, track: str, name: str, filename: str, description: str
) -> None:
    original = {"name": name, "track": track, "description": description, "content": "Original body"}
    seeded = await service.commit_results(recall_files=[original])
    original_id = seeded["recall_files"][0]["id"]
    workspace = lifecycle.MemorizeWorkspace(tmp_path / "workspace")
    session = MemorizeInput(items=[MessageInput(role="user", content="Remember Markdown formatting")])
    await lifecycle.prepare_memorize(session, workspace, service, verify_command="memu verify")

    mirror = getattr(workspace, track) / filename
    markdown = mirror.read_text(encoding="utf-8")
    assert f"name: {name}\n" in markdown
    updated_body = "Updated body\n---\nAnother section"
    mirror.write_text(markdown.replace("Original body", updated_body), encoding="utf-8")
    await lifecycle.commit_memorize(workspace, service)

    stored = (await service.list_all_recall_files())["recall_files"]
    assert len(stored) == 1
    assert stored[0]["id"] == original_id
    assert {key: stored[0][key] for key in original} == {**original, "content": updated_body}


async def test_commit_consolidates_cross_file_duplicate(service: MemoryService) -> None:
    """A fresh fact supersedes its older self in a *differently named* file (#630).

    The (track, name) key never collides for day-stamped or renamed files, so before
    consolidation two copies of one fact accumulated forever and retrieval ranked them
    as equals. The replacement must be two-sided: the stale segment goes away AND the
    line is pruned from the old file's content, or the file's next recommit would
    resurrect it.
    """
    await service.commit_results(
        recall_files=[
            {
                "name": "homelab-0731",
                "track": "memory",
                "description": "server notes",
                "content": "# H\nssh password is hunter2",
            }
        ]
    )
    result = await service.commit_results(
        recall_files=[
            {
                "name": "homelab-0815",
                "track": "memory",
                "description": "server notes",
                "content": "ssh password is hunter3",
            }
        ]
    )

    assert len(result["consolidations"]) == 1
    c = result["consolidations"][0]
    assert c["replaced_text"] == "ssh password is hunter2"
    assert c["replaced_in_recall_file_id"] != c["source_recall_file_id"]

    listed = await service.list_all_recall_files()
    by_name = {f["name"]: f for f in listed["recall_files"]}
    # The stale line is gone from the old file's content ...
    assert "hunter2" not in (by_name["homelab-0731"]["content"] or "")
    # ... and the store holds exactly one copy of the fact.
    segments = service._get_database().recall_file_segment_repo.list_segments({"track": "memory"})
    texts = [s.text for s in segments]
    assert texts.count("ssh password is hunter3") == 1
    assert "ssh password is hunter2" not in texts


async def test_commit_keeps_distinct_facts(service: MemoryService) -> None:
    """Consolidation merges same-fact segments only; unrelated facts are untouched."""
    await service.commit_results(
        recall_files=[{"name": "profile", "track": "memory", "description": "who", "content": "likes coffee"}]
    )
    result = await service.commit_results(
        recall_files=[{"name": "skills", "track": "memory", "description": "what", "content": "knows deploy"}]
    )
    assert result["consolidations"] == []
    segments = service._get_database().recall_file_segment_repo.list_segments({"track": "memory"})
    assert sorted(s.text for s in segments) == ["knows deploy", "likes coffee"]


async def test_consolidation_is_scoped_per_user(service: MemoryService) -> None:
    """One user's commit never reaches into another user's memory."""
    await service.commit_results(
        recall_files=[
            {"name": "homelab", "track": "memory", "description": "servers", "content": "ssh password is hunter2"}
        ],
        user={"user_id": "alice"},
    )
    result = await service.commit_results(
        recall_files=[
            {"name": "homelab", "track": "memory", "description": "servers", "content": "ssh password is hunter3"}
        ],
        user={"user_id": "bob"},
    )
    assert result["consolidations"] == []
    segments = service._get_database().recall_file_segment_repo.list_segments({"track": "memory"})
    assert {s.text for s in segments} == {"ssh password is hunter2", "ssh password is hunter3"}


async def test_consolidation_leaves_same_payload_facts_alone(service: MemoryService) -> None:
    """Two near-identical facts arriving in one payload coexist.

    Decisions run against a pre-write snapshot, so neither side of a same-payload
    near-duplicate pair can delete the other — otherwise the pair would annihilate
    and the fact would vanish entirely. They settle on the next commit that
    touches either file.
    """
    result = await service.commit_results(
        recall_files=[
            {"name": "first", "track": "memory", "description": "d", "content": "ssh password is hunter2"},
            {"name": "second", "track": "memory", "description": "d", "content": "ssh password is hunter3"},
        ]
    )
    assert result["consolidations"] == []
    segments = service._get_database().recall_file_segment_repo.list_segments({"track": "memory"})
    assert sorted(s.text for s in segments) == ["ssh password is hunter2", "ssh password is hunter3"]
