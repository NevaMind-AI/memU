# Changelog

These are stable `memu-cli` releases, dated by their first upload to PyPI (UTC). See [GitHub Releases](https://github.com/NevaMind-AI/memU/releases) for downloads, full announcements and pre-release details.

On July 15, 2026, memU switched to [a new distribution](https://github.com/NevaMind-AI/memU/pull/495) with its own version numbers starting at 0.1.0. In the new architecture, the agent decides what to remember and the service uses embeddings rather than calling a chat model.

**Migrating from `memu-py`?** Both packages provide the `memu` module. Install `memu-cli` in a fresh environment or uninstall `memu-py` first. See [legacy releases](#memu-py) if your application still needs the old API.

## [0.10.0](https://pypi.org/project/memu-cli/0.10.0/) · 2026-08-05

- Fixed silent loss of client events. Each action and outcome now has a distinct event name. `retrieve` attempts to send its event immediately.
- **For raw event consumers:** update parsers and dashboards for the new names and read environment and session fields from `context` ([#621](https://github.com/NevaMind-AI/memU/pull/621)). CLI commands and configuration are unchanged.

## [0.9.0](https://pypi.org/project/memu-cli/0.9.0/) · 2026-08-04

- Added client lifecycle event reporting, enabled by default. Set `MEMU_TELEMETRY=0` to turn it off.
- OpenClaw now reads per-agent SQLite session stores as well as JSONL transcripts. Scheduled memory extraction skips its own session.
- Fixed duplicate segments in the PostgreSQL cache after repeated queries and prevented cron from truncating long extraction prompts.

## [0.8.0](https://pypi.org/project/memu-cli/0.8.0/) · 2026-07-27

- Added the Cola adapter. Uninstalling one host now removes its retrieval skill without affecting other hosts.
- Committing a job clears its temporary files. Sessions with no resources no longer produce empty resource jobs.

## [0.7.0](https://pypi.org/project/memu-cli/0.7.0/) · 2026-07-26

- Fixed Windows scheduled task installation and verification by reading subprocess output as UTF-8.
- WorkBuddy now installs retrieval instructions in `SOUL.md`.

## [0.6.0](https://pypi.org/project/memu-cli/0.6.0/) · 2026-07-26

- Lowered the minimum Python version to 3.11 and removed the Rust build requirement.
- **API change:** `list_all_recall_files` now returns a page. Pass `next_cursor` as `cursor` until it is `null` to read every file ([#580](https://github.com/NevaMind-AI/memU/pull/580)). The `memu list-files` command fetches all pages automatically.
- Added automatic updates for host instruction templates and guides, and Windows Task Scheduler support for Cursor. Hermes now receives retrieval instructions directly.

## [0.5.0](https://pypi.org/project/memu-cli/0.5.0/) · 2026-07-24

- The same CLI can now use cloud memory with `MEMU_MEMORY_MODE=cloud`. Local storage remains the default.
- Isolated each host's working files so concurrent memory jobs no longer overwrite one another. Recommitting a recall file now updates its description.
- **Storage change:** `category` became `recall_file` and the file–resource link table was removed. Check custom queries against the [schema changes](https://github.com/NevaMind-AI/memU/pull/542) before upgrading.

## [0.4.0](https://pypi.org/project/memu-cli/0.4.0/) · 2026-07-23

- Added WorkBuddy support and retrieval skills for Codex, Claude Code, Hermes and OpenClaw.
- Session cursors and snapshots now advance at commit rather than preparation, so interrupted jobs can retry the same messages.
- Fixed embedding result unpacking and piped output on Windows. Embedding requests to loopback addresses now bypass proxies.

## [0.3.0](https://pypi.org/project/memu-cli/0.3.0/) · 2026-07-15

- Added adapters for Claude Code, Cursor, OpenClaw and Hermes. Other agents can use `memu-agent`.
- Added `SKILL.md` as a single starting point for agent-guided installation.

## [0.2.0](https://pypi.org/project/memu-cli/0.2.0/) · 2026-07-15

- [Reduced `MemoryService` to three operations](https://github.com/NevaMind-AI/memU/pull/485): `list_all_recall_files`, `progressive_retrieve` and `commit_results`. Use `memu list-files`, `memu retrieve` and `memu commit` from the CLI.
- `MEMU_EMBED_PROVIDER` now selects the embedding provider. `MEMU_LLM_PROVIDER` remains a fallback.

## [0.1.0](https://pypi.org/project/memu-cli/0.1.0/) · 2026-07-15

- First `memu-cli` release on PyPI, with the `memu` command and the `memu-codex` adapter.

## Legacy releases: memu-py {#memu-py}

Maintenance of `memu-py` has ended. [v1.5.1 is the final release](https://github.com/NevaMind-AI/memU/releases/tag/v1.5.1). For earlier changes, see the [archived changelog](https://github.com/NevaMind-AI/memU/blob/v1.5.1/CHANGELOG.md).
