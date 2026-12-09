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

## Index, naming, and splitting {#organization}

During `prepare`, memory jobs receive a compact snapshot index (`path | name | chars | description`, capped at 200 entries) instead of preloading every file body or writing an extra index file into `memory/`:

- **Routing cues, not proof**: filenames and one-line descriptions only narrow down candidates. If a related file is under ~1,200 characters, the extractor reads its full body before deciding to patch or skip; if a file is already `>= 1,200` characters or covers a different subject/work/module, it opens a sibling file instead of bloating the existing one past ~1,500 characters.
- **Domain-prefixed naming**: files use lowercase ASCII kebab-case prefixed by `<domain>-<topic>-<anchor>` (for example, `proj-<project>-<area>`, `ops-<tool>-<issue>`, `lit-<work>-<focus>`, `music-<topic>`, `profile-<area>`) rather than catch-all names like `misc` or `notes`.
- **Multi-branch long sessions**: when a single long conversation covers `>= 2` independently retrievable sub-topics, works, or distinct corrections, extraction splits them into 2–4 focused sibling files sharing the `<domain>-<topic>` prefix so earlier details are not compressed away.
- **Explicit stances and scope limits**: user preferences, binary choices, scope bounds (`applies ONLY to X, NOT Y`), and factual corrections (`<wrong claim> -> <corrected fact>`) are written as concrete verdicts rather than neutral `"compared A and B"` summaries.
- **Language parity**: `name` stays lowercase ASCII kebab-case, while `description` and memory lines use the conversation's primary natural language (prose or single-line facts, not Markdown tables).

## Trigger timing and latency {#timing}

Memorization runs asynchronously and independently of [Retrieval and injection](retrieval.md):

- **Codex, Claude Code, pi, and Hermes**: native hooks launch detached background workers guarded by a per-host workspace lock and a 30-minute startup cooldown.
- **Cursor, OpenClaw, and WorkBuddy**: configured schedules or explicit `prepare` / `commit` runs mine completed sessions.

Worker sessions record their own IDs and are excluded from future `prepare` scans so memorization never mines itself. Because processing happens out of band, a message from the current turn is not guaranteed to be searchable immediately.

## Benchmark validation {#benchmark}

The extraction rules and lightweight index are evaluated on [`XnneHangLab/memory-bench`](https://github.com/XnneHangLab/memory-bench) against mixed **StoryTalk + Coding + Music** conversations (using Ollama `bge-m3` embeddings and `deepseek-flash` / `deepseek-v4.1-flash`):

- **Index, `no-op` gate, and domain-prefixed splitting** ([Epoch 1 ablations](https://github.com/XnneHangLab/memory-bench)): compared with the unindexed baseline (`71.8` positive recall, `32.7` negative over-writes), adding the lightweight index, strict `no-op` gate, `<domain>-<topic>-<anchor>` naming, and ~1,200-character soft split raised positive recall to **`88.4`** and cut negative over-writes to **`6.9`** (`877` avg recall tokens).
- **Multi-file split and explicit stances** ([`memory-bench#71`](https://github.com/XnneHangLab/memory-bench/pull/71)): on the 52-session Epoch 2 suite (`v0.7` -> `v0.7.1`), enforcing sibling splits on multi-branch long sessions and explicit preference/correction verdicts raised overall positive recall from `79.0` to **`84.3`** (multi-branch long-session probes `MAR-*` jumped from `53.1%` to **`87.5%`**) and cut white-box ungrounded writes (`N1`) from `25.6%` to **`7.7%`**.
