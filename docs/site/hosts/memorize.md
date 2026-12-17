# Memorization and extraction

Background memorization turns recent host conversations into durable files through the shared `prepare -> self-evolve -> commit` pipeline. The host runs the extraction pass using its own model and tools while `MemoryService` itself stays embedding-only.

## What gets memorized {#tracks}

Each bridging cycle writes across up to three tracks:

- **`memory/` (user memory)**: durable, user-specific facts that generalize across sessions—engineering architecture decisions, recurring debugging traps, creative and cultural tastes (literature, film, music), personal background or habits, communication preferences, and explicit user corrections.
- **`skill/` (reusable workflows)**: multi-step procedures and troubleshooting patterns mined from full transcripts (including tool calls).
- **`resources` (workspace files)**: paths and one-line summaries of files created or modified during a session, logged during skill jobs and verified before commit. Cloud does not yet persist or retrieve workspace resources.

## What is skipped {#noop}

Extraction applies a strict **no-op gate** so transient chatter does not pollute future retrieval:

- Brief 1–2 turn objective lookups (factual Q&A, syntax/API checks, plot or background trivia) and routine execution with no personal stance, pushback, premise correction, personal experience, or reusable constraint are skipped—even when the conversation mentions an entity already in memory.
- Missing files on disk do not delete stored memories. Clearing an existing memory requires keeping its frontmatter `name`/`description`, setting `empty: true`, and leaving the body blank; `commit` removes the stale empty marker and cleared mirror.

Claude Code's generated compaction summaries are skipped during `prepare`. New messages after a summary remain eligible for memorization.

## Index, naming, and splitting {#organization}

During `prepare`, memory jobs receive a compact snapshot index (`path | name | chars | [updated_at |] description`, capped at 200 entries) from the shared read mirror instead of preloading every file body or writing an extra index file into `memory/`:

- **Routing cues, not proof**: filenames and one-line descriptions only narrow down candidates. If a related file is under ~1,200 characters, the extractor reads its full body before deciding to patch or skip; if a file is already `>= 1,200` characters or covers a different subject/work/module, it opens a sibling file instead of bloating the existing one past ~1,500 characters.
- **Domain-prefixed naming**: files use lowercase ASCII kebab-case prefixed by `<domain>-<topic>-<anchor>` (for example, `proj-<project>-<area>`, `ops-<tool>-<issue>`, `lit-<work>-<focus>`, `music-<topic>`, `profile-<area>`) rather than catch-all names like `misc` or `notes`.
- **Multi-branch long sessions**: when a single long conversation covers `>= 2` independently retrievable sub-topics, works, or distinct corrections, extraction splits them into 2–4 focused sibling files sharing the `<domain>-<topic>` prefix so earlier details are not compressed away.
- **Explicit stances and scope limits**: user preferences, binary choices, scope bounds (`applies ONLY to X, NOT Y`), and factual corrections (`<wrong claim> -> <corrected fact>`) are written as concrete verdicts rather than neutral `"compared A and B"` summaries.
- **Language parity**: `name` stays lowercase ASCII kebab-case, while `description` and memory lines use the conversation's primary natural language (prose or single-line facts, not Markdown tables).

## Read/write workspace layout {#workspace}

Host memorization and retrieval organize `~/.memu/` like temporary per-run worktrees checked out alongside one shared read-only mirror:

```text
~/.memu/
├── memory/                             # [Shared read mirror] Refreshed from store; read-only for agents
├── skill/                              # [Shared read mirror] Skill files from store; read-only for agents
├── runs/
│   └── run-<id>/                       # [Per-run staging workspace] Isolated write dir; removed after clean commit
│       ├── .run.json
│       ├── .memory_manifest.json       # Pre-commit hash baseline for this run
│       ├── .resource.tmp / resources.md
│       ├── sessions/                   # Sliced transcripts for this batch
│       ├── jobs/                       # Generated instructions pointing read={mirror}, write=run-<id>
│       ├── memory/                     # Writable memory edits for this run only
│       └── skill/                      # Writable skill edits for this run only
└── hosts/
    └── <host>/                         # [Per-host state] Cursors, self-sessions, active-run pointer, lock, logs
```

- **Shared read-only mirror (`~/.memu/memory/`, `~/.memu/skill/`)**: cached from the store with three distinct update scopes (and frontmatter `updated_at` preserved whenever returned):
  - **`prepare`**: full store sync across every page, atomically writing current files and pruning stale/deleted markdown files once the sweep finishes.
  - **`retrieve`**: incremental update of only the matched hit files returned for that query (without scanning or pruning unrelated files).
  - **`commit`**: once `commit_results` succeeds, incrementally writes newly committed files back to the mirror and immediately deletes any `memory` file cleared via `empty: true`. Extraction jobs read existing files from here without modifying them.
- **Isolated per-run staging (`~/.memu/runs/run-<id>/`)**: each `prepare` allocates a dedicated `run-<id>` workspace holding `sessions/`, `jobs/`, `.memory_manifest.json`, `.resource.tmp`, `resources.md`, and staging `memory/` / `skill/` write directories. Concurrent `retrieve` calls or subsequent `prepare` runs never overwrite uncommitted edits here. `verify-resources --run-id <id>` and `commit --run-id <id>` target a specific run, and `commit` verifies pre-commit SHA-256 digests after the backend responds so mid-commit edits on disk are never cleared or swallowed. Clean completed run directories are removed automatically.
- **Per-host state (`~/.memu/hosts/<host>/`)**: host-scoped session cursors (`.session_manifest.<host>.json`), self-session filters, active-run pointer (`.bridging_active_run.<host>.json`), lock, cooldown, and hook logs remain isolated per host.

Each run stages its own session progress. If you run `prepare` twice and commit only the first run with `commit --run-id <id>`, turns seen only by the second run remain eligible for the next `prepare`. Committing an older run later does not rewind an already committed position in the same transcript.

Override the shared mirror or runs root with `MEMU_MIRROR_DIR` and `MEMU_RUNS_DIR` (see [Configuration](../reference/configuration.md#environment)).

## Trigger timing and latency {#timing}

Memorization runs asynchronously and independently of [Retrieval and injection](retrieval.md):

- **Codex, Claude Code, pi, Hermes, Cursor, OpenClaw, and WorkBuddy**: host lifecycle hooks or plugins launch detached background workers guarded by a per-host workspace lock and a 30-minute startup cooldown (`prepare` / `commit` remain available for manual runs).

Worker sessions record their own IDs and are excluded from future `prepare` scans so memorization never mines itself. Because processing happens out of band, a message from the current turn is not guaranteed to be searchable immediately.

## Long and compacted sessions {#long-sessions}

Upstream host harnesses can compact long conversations (e.g., Pi `compaction`, Claude Code `compact_boundary`) or accumulate megabytes of base64 screenshots and bulky tool outputs inside a single session log. To prevent worker context overflow and tool read truncation during `prepare -> self-evolve -> commit`:

- **Track-aware dehydration**: `memory` transcripts (`<idx>.jsonl`) keep conversational prose only—stripping `thinking` traces, embedded tool payloads, binary/base64 media, and transport wrapper tags—while `skill` transcripts (`<idx>_full.jsonl`) strip `thinking` and binary media and head+tail bound large tool inputs/outputs.
- **Budgeted windowing and delimiters**: Oversized session deltas are split along upstream compaction boundaries first (whenever a window overflows) and user-turn boundaries second (`~32 KB` memory / `~45 KB` skill per window), staging `partial: true` cursors so unfinished split sessions continue in the next cycle even behind newer sessions. Small single-window chats (`<= 16 KB` memory and `<= 20 KB` skill) are coalesced up to 6 per group with `{"memu_boundary": "session_start", ...}` delimiters, and mid-session or post-compaction continuations attach a bounded read-only grounding section in job instructions without polluting `<idx>.jsonl`.
- **Job-group cap (`--max-jobs`)**: `--max-jobs` (default `10`) bounds the number of prepared output pairs per run (up to `2 * max_jobs + 1` job instruction files, i.e., `21` by default) rather than raw source session count—so one run can pack up to `60` small sessions via coalescing, or advance the leading `10` prefix windows of an oversized session while leaving the tail staged via `partial: true`.
- **Dynamic worker batching and streaming micro-commit**: Hook-driven runs pack small prepared outputs together (`<= 50 KB` total per headless worker call) while isolating split or large windows one-per-worker. Each batch commits immediately to the store and shared read mirror, refreshes remaining job memory indexes, and advances `.session_manifest.<host>.json` incrementally so crashes or reaching `MEMU_MEMORIZE_BATCH_BUDGET_SECONDS` (default 20 minutes) never discard completed batches. If a worker or batch commit fails, run `prepare` again or wait for the next hook. `hook-run` owns its workspace even for a single batch or a terminal invocation. Manual `commit` skips these workspaces and rejects their `--run-id`. Each manual run stages its own cursor, so committing it only advances the turns it covered.

## Benchmarks {#benchmark}

We test these extraction rules on [`XnneHangLab/memory-bench`](https://github.com/XnneHangLab/memory-bench) across mixed coding, music, and story conversations:

- Adding the snapshot index, strict no-op gate, and topic splitting raised positive recall from 71.8 to 84–88, while cutting accidental writes from casual chatter down from 32.7 to around 7.
- Splitting multi-topic long sessions into sibling files and writing explicit preference verdicts raised long-conversation recall from 53.1% to 87.5% (see [memory-bench#71](https://github.com/XnneHangLab/memory-bench/pull/71)).
