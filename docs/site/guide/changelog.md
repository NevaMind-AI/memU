# Changelog

Stable `memu-cli` releases by first PyPI upload (UTC). [Downloads, announcements and pre-releases](https://github.com/NevaMind-AI/memU/releases) · [Legacy `memu-py`](#memu-py)

## 0.11.0 · <time>2026-12-30</time>

[PyPI](https://pypi.org/project/memu-cli/0.11.0/) · [GitHub Release](https://github.com/NevaMind-AI/memU/releases/tag/memu-cli-v0.11.0) · [SKILL.md](https://docs.memu.pro/skills/0.11.0/SKILL.md)

- **Upgrading from 0.10.0?** The host `docs` command group is gone. Refresh cached `SKILL.md` copies and update scripts: for Codex, replace `memu-codex docs install` with `memu-codex install` and `memu-codex docs uninstall` with `memu-codex uninstall`. These commands change host settings. Use `--help` to inspect options first.
- Direct installation now covers Codex, Claude Code, pi, Hermes, Cursor, OpenClaw and WorkBuddy. The installer reuses existing settings or prompts for a Cloud API key or Local database and embedding settings.
- Background memorization processes long sessions in batches. After a failure, the next run resumes after the last successfully committed batch.
- Each release now has a versioned `SKILL.md`. Use the link above for the 0.11.0 instructions.

## 0.10.0 · <time>2026-08-05</time>

[PyPI](https://pypi.org/project/memu-cli/0.10.0/) · [GitHub Release](https://github.com/NevaMind-AI/memU/releases/tag/memu-cli-v0.10.0) · [SKILL.md](https://docs.memu.pro/skills/0.10.0/SKILL.md)

- Fixed silent loss of client events. CLI commands and configuration are unchanged.
- **If you process raw events**, update parsers and dashboards for the new event names and read environment and session fields from `context` ([#621](https://github.com/NevaMind-AI/memU/pull/621)). Each action and outcome now has a distinct name.
- `retrieve` now attempts to send its event immediately.

## [0.9.0](https://pypi.org/project/memu-cli/0.9.0/) · <time>2026-08-04</time>

- Added client lifecycle event reporting, enabled by default. Set `MEMU_TELEMETRY=0` to turn it off.
- OpenClaw now reads per-agent SQLite session stores as well as JSONL transcripts.
- Scheduled memory extraction skips its own session.
- Fixed duplicate segments in the PostgreSQL cache after repeated queries.
- Prevented cron from truncating long extraction prompts.

## [0.8.0](https://pypi.org/project/memu-cli/0.8.0/) · <time>2026-07-27</time>

- Added the Cola adapter.
- Uninstalling one host now removes its retrieval skill without affecting other hosts.
- Committing a job clears its temporary files.
- Sessions with no resources no longer produce empty resource jobs.

## [0.7.0](https://pypi.org/project/memu-cli/0.7.0/) · <time>2026-07-26</time>

- Fixed Windows scheduled task installation and verification by reading subprocess output as UTF-8.
- WorkBuddy now installs retrieval instructions in `SOUL.md`.

## [0.6.0](https://pypi.org/project/memu-cli/0.6.0/) · <time>2026-07-26</time>

- **Python API: update calls to `list_all_recall_files`** to handle pagination. Pass each `next_cursor` back as `cursor` until `next_cursor` is `null` ([#580](https://github.com/NevaMind-AI/memU/pull/580)).
- The CLI command `memu list-files` fetches all pages automatically.
- Lowered the minimum Python version to 3.11 and removed the Rust build requirement.
- Host instruction templates and guides now update automatically.
- Added Windows Task Scheduler support for Cursor.
- Hermes now receives retrieval instructions directly.

## [0.5.0](https://pypi.org/project/memu-cli/0.5.0/) · <time>2026-07-24</time>

- **If you write custom queries**, check them against the [new schema](https://github.com/NevaMind-AI/memU/pull/542) before upgrading. `category` became `recall_file` and the file–resource link table was removed.
- Set `MEMU_MEMORY_MODE=cloud` to use cloud memory with the same CLI commands. Local storage remains the default.
- Isolated each host's working files so concurrent memory jobs no longer overwrite one another.
- Recommitting a recall file now updates its description.

## [0.4.0](https://pypi.org/project/memu-cli/0.4.0/) · <time>2026-07-23</time>

- Added WorkBuddy support.
- Added retrieval skills for Codex, Claude Code, Hermes and OpenClaw.
- Session cursors and snapshots now advance at commit rather than preparation, so interrupted jobs can retry the same messages.
- Fixed embedding result unpacking.
- Embedding requests to loopback addresses now bypass proxies.
- Fixed piped output on Windows.

## [0.3.0](https://pypi.org/project/memu-cli/0.3.0/) · <time>2026-07-15</time>

- Added adapters for Claude Code, Cursor, OpenClaw and Hermes. Other agents can use `memu-agent`.
- Added `SKILL.md` as a single starting point for agent-guided installation.

## [0.2.0](https://pypi.org/project/memu-cli/0.2.0/) · <time>2026-07-15</time>

- [Reduced `MemoryService` to three operations](https://github.com/NevaMind-AI/memU/pull/485): `list_all_recall_files`, `progressive_retrieve` and `commit_results`. Use `memu list-files`, `memu retrieve` and `memu commit` from the CLI.
- `MEMU_EMBED_PROVIDER` now selects the embedding provider. `MEMU_LLM_PROVIDER` remains a fallback.

## [0.1.0](https://pypi.org/project/memu-cli/0.1.0/) · <time>2026-07-15</time>

- First `memu-cli` release on PyPI, with the `memu` command and the `memu-codex` adapter.

## Legacy releases: memu-py {#memu-py}

Maintenance of `memu-py` has ended. [v1.5.1 is the final release](https://github.com/NevaMind-AI/memU/releases/tag/v1.5.1). For earlier changes, see the [archived changelog](https://github.com/NevaMind-AI/memU/blob/v1.5.1/CHANGELOG.md).

On July 15, 2026, memU [switched to `memu-cli`](https://github.com/NevaMind-AI/memU/pull/495) with independent version numbers starting at 0.1.0. In the new architecture, the agent decides what to remember and the service uses embeddings rather than calling a chat model.

**Migrating from `memu-py`?** Install `memu-cli` in a fresh environment or uninstall `memu-py` first. Both packages provide the `memu` module.
