# Memorization and extraction

memU extracts preferences, project decisions, and reusable procedures from recent conversations for [retrieval in later sessions](retrieval.md). The host uses its own model and tools to extract memories. `MemoryService` only calls the embedding model.

## When can I retrieve a new memory? {#timing}

A new memory becomes available after the background task commits it. The next retrieval may happen before that commit finishes.

Codex, Claude Code, pi, Hermes, Cursor, OpenClaw, and WorkBuddy start background tasks through hooks or plugins. Each host has its own lock and a 30-minute cooldown between starts. After the cooldown, the next eligible host event triggers a run.

## How do I save something right away? {#active}

Install the optional `memu-memorize` skill, then ask your agent to remember something. It processes only the relevant messages and commits them in the current session, without waiting for the background cooldown.

```sh
memu-claude-code install-memorize-skill   # or memu-codex / memu-pi / memu-openclaw
```

Open a new session afterwards. The agent may also use the skill on its own when a completed task settles a lasting preference, decision, or workflow. Whether it does depends on the host and model. Each save uses your session's model and tokens.

- **Without the skill.** On any host, ask the agent to run `memu memorize instructions` and follow the guide. The command only prints the guide; it saves nothing by itself.
- **Background memorization continues.** It may read the same conversation later. The memory index lets it update the existing file instead of adding a duplicate, but this is up to the model.
- **To remove it,** run `memu-claude-code remove-memorize-skill`. The host's `uninstall` command also removes it. memU leaves a skill with this name alone if you wrote or edited it: installation stops, and so does uninstall if you edited memU's copy.

## Which runs can I commit manually? {#commit}

**Check which command created the run.** `hook-run` always commits automatically, even when you launch it from a terminal or it produces just one batch.

| Starting command | Who commits? | What if it fails? |
| --- | --- | --- |
| `hook-run` | The pipeline commits each completed batch | Wait for the next automatic run or start a fresh manual run with `prepare` |
| `prepare` | You or the host agent run `commit` after completing the generated jobs | Check the drafts and resources in that workspace, fix the problem, and retry the commit |

The job path printed by `prepare` includes the run ID. For example, `runs/run-abc/jobs` belongs to `run-abc`.

- To target one manual run, verify its resources with `verify-resources --run-id run-abc`, then run `commit --run-id run-abc`.
- Without an ID, `commit` checks pending manual workspaces for the current host. It skips files, resources, and progress from automatic runs. It reports an error if only automatic workspaces remain or you explicitly target one by ID.

## Where does a failed run resume? {#recovery}

A **cursor** records how far memU has committed each conversation. `prepare` stages progress in its own workspace. A successful commit updates the host's cursor.

**When to retry.** The 30-minute cooldown starts when the automatic run begins and stays in effect even if the run fails. Retrying `hook-run` immediately may return `status=cooldown`. To process the remaining turns right away, start a fresh manual run with `prepare`.

Suppose an automatic run splits six turns into two batches of three. Whether the worker fails or the backend rejects a commit, the last successful batch determines where processing resumes.

| What happened? | Confirmed turns | Next run |
| --- | --- | --- |
| Batch 1 failed after writing files | None | Starts at turn 1 |
| Batch 1 succeeded, then batch 2 failed or the time budget expired before it started | 1–3 | Starts at turn 4 |
| Both batches succeeded | 1–6 | Waits for new messages |

**Overlapping manual runs** also track progress separately. Suppose A reads through turn 3 and B reads through turn 6. If you commit only A, the next `prepare` can still pick up turns 4–6. If you commit B first and A later, the cursor stays at turn 6. When a host rewrites a transcript, a late commit from the old version cannot overwrite progress in the new one.

## What gets memorized? {#tracks}

| Output | Contents | Example |
| --- | --- | --- |
| `memory/` | Preferences, background, decisions, and corrections useful across sessions | “Use pnpm for this project. Keep npm for my other projects.” |
| `skill/` | Procedures extracted from conversations and tool calls | How to reproduce and diagnose a build failure |
| `resources` | Paths and one-line summaries of files created or modified during the session | `docs/setup.md` describes local installation |

Skill jobs record resource paths for verification before commit. Cloud does not yet store or retrieve workspace resources.

## Why did a session produce no new memory? {#noop}

- **No reusable information.** Asking “How do I install dependencies with pnpm?” alone expresses no preference or project constraint. Brief factual questions, plot summaries, and routine tasks can also be skipped even when they mention a familiar project or work.
- **Generated summaries.** `prepare` skips Claude Code compaction summaries. New messages after the summary remain eligible.
- **Worker sessions.** Background workers record their own session IDs so future scans can exclude their conversations.

## How are memory files organized? {#organization}

`prepare` gives each memory job an index of up to 200 entries from the shared mirror. Entries include the path, name, character count, optional `updated_at`, and description. The agent reads file contents on demand. No extra index file appears in `memory/`.

1. **Read before editing.** Names and descriptions help locate candidates. For a related file under about 1,200 characters, the agent reads the full text before deciding whether to update it. Near that size or for a different subject, it creates a sibling file to keep each file under about 1,500 characters.
2. **Split by topic.** When a long conversation covers several independently searchable topics or corrections, the agent creates 2–4 files with a shared prefix. Names use lowercase ASCII kebab-case, such as `proj-shop-build` and `proj-shop-deploy`. Avoid catch-all names like `misc` or `notes`.
3. **Keep the decision and its scope.** Write the `description` and body in the conversation's primary language. Record what the user chose, where it applies, and which earlier claim a correction replaces. Use short paragraphs or single-line facts and avoid Markdown tables in memory files.

**To clear a stored memory**, keep `name` and `description` in the frontmatter, set `empty: true`, clear the body, and commit. A successful commit removes the empty marker and the corresponding mirror file. Deleting a local file alone leaves the stored memory intact.

## Where are files and progress stored? {#workspace}

The default layout has two sets of `memory/` and `skill/` directories. Agents read existing files from the shared mirror and write drafts only in the current run's workspace.

```text
~/.memu/
├── memory/                     # Shared read-only mirror
├── skill/                      # Shared read-only mirror
├── runs/run-<id>/              # This run's workspace
│   ├── sessions/               # Transcript slices
│   ├── jobs/                   # Job instructions
│   ├── memory/                 # Memory drafts
│   ├── skill/                  # Skill drafts
│   ├── resources.md            # Resources to submit
│   └── .session_manifest.<host>.json.pending
└── hosts/<host>/
    └── .session_manifest.<host>.json  # Confirmed session progress
```

Each host also keeps its own active-run pointer, worker session IDs, lock, cooldown, and logs. Use `MEMU_MIRROR_DIR` and `MEMU_RUNS_DIR` to [change the mirror and workspace locations](../reference/configuration.md#environment).

::: details When does the mirror refresh and when are drafts removed?
- `prepare` syncs every page from the store and prunes stale mirror files only after the full sync succeeds.
- `retrieve` refreshes only files matched by the query.
- `commit` updates affected mirror files after success and removes cleared memories. The frontmatter and index preserve `updated_at` when the backend returns it.

Each workspace records run metadata in `.run.json`, file hashes in `.memory_manifest.json`, and temporary resource paths in `.resource.tmp`. The `.streaming` marker identifies workspaces that the pipeline commits automatically.

Concurrent retrieval and later `prepare` runs leave drafts intact. When the backend responds, memU checks the SHA-256 hashes recorded before submission to preserve edits made during the commit. It removes the workspace after a successful commit with no edits left over.
:::

## How are long sessions batched? {#long-sessions}

`prepare` groups new messages into one or more file pairs. `hook-run` assigns those pairs to worker batches. After each batch commits, memU refreshes the shared mirror and the memory indexes for remaining jobs.

| Limit | Default behavior |
| --- | --- |
| File pair | About 32 KB for memory and 45 KB for skills. Oversized sessions split at compaction boundaries first, then at user turns |
| Short sessions | Up to 6 adjacent sessions can share a pair when each fits within 16 KB for memory and 20 KB for skills |
| Per `prepare` | `--max-jobs` defaults to 10 pairs. A run can cover up to 60 short sessions or the first 10 windows of one long session |
| Automatic batch | Up to 4 small pairs totaling at most 50 KB. Large pairs and split windows run individually |
| Automatic run time | `MEMU_MEMORIZE_BATCH_BUDGET_SECONDS` defaults to 1,200 seconds (20 minutes). When the budget expires, the current batch commits and the next run picks up the rest |

::: details What does each file pair contain?
- `<idx>.jsonl` keeps conversational text for memory jobs. It strips reasoning traces, tool calls and results, binary media, and transport tags.
- `<idx>_full.jsonl` also strips reasoning traces and binary media but retains tool calls for skill jobs. Long arguments and outputs keep their beginning and end.

Each pair generates two job instructions, plus one resource verification job per nonempty run. The default limit allows up to 21 instructions. A `session_start` delimiter separates combined sessions. For continuations, prior context and compaction summaries appear only as read-only references in the instructions. A `partial: true` cursor keeps unfinished sessions eligible even when newer sessions arrive.
:::

## Benchmarks {#benchmark}

[`XnneHangLab/memory-bench`](https://github.com/XnneHangLab/memory-bench) evaluates extraction across mixed coding, music, and literary conversations.

- Adding the compact index, skip rules, and topic splitting raised positive recall from 71.8 to 84–88 and reduced accidental writes from casual chatter from 32.7 to about 7.
- Splitting multi-topic sessions into sibling files and recording explicit preferences raised long-conversation recall from 53.1% to 87.5%. See [memory-bench#71](https://github.com/XnneHangLab/memory-bench/pull/71).
