![memU Banner](assets/banner.png)

<div align="center">

# memU

### Personal memory, stored as Wiki

**Across Sessions. Across Agents. Across Devices.**

[![PyPI version](https://badge.fury.io/py/memu-cli.svg)](https://badge.fury.io/py/memu-cli)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Discord](https://img.shields.io/badge/Discord-Join%20Chat-5865F2?logo=discord&logoColor=white)](https://discord.com/invite/hQZntfGsbJ)
[![Twitter](https://img.shields.io/badge/Twitter-Follow-1DA1F2?logo=x&logoColor=white)](https://x.com/memU_ai)

<a href="https://trendshift.io/repositories/17374" target="_blank"><img src="https://trendshift.io/api/badge/repositories/17374" alt="NevaMind-AI%2FmemU | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

</div>

---

memU is a lightweight, agent-driven memory system that gives users a shared LLM wiki across sessions, agents, and devices. It automatically distills your own reusable skills from your agent history. Its core memory logic is only 500 lines — compact enough to inspect, understand, and adapt.

## Documentation

Read the guides in [English](docs/site/index.md) or [简体中文](docs/site/zh/index.md).
They cover setup, host adapters, configuration, the service API, and troubleshooting.
To browse the site locally:

```sh
pnpm --dir docs install --frozen-lockfile
pnpm --dir docs dev
```

Requires Node.js 22.12+ and pnpm 11.15.1. Production build and preview commands are in the
[documentation guide](docs/site/development/documentation.md).

## Quick start

The [0.11.0 setup guide](docs/site/guide/getting-started.md) covers Codex, Claude Code, Cursor, OpenClaw, Hermes, WorkBuddy and pi. **PyPI stable 0.10.0** has no `memu-pi` or top-level host `install` / `uninstall` commands. Check `<binary> --help` and follow the installed version's `docs install` or `docs uninstall` guide. [Using Cola or generic? Clean up before upgrading.](#upgrading-from-cola-or-generic)

**Ask your agent** to set up the current host:

> Read [https://memu.pro/SKILL.md](https://memu.pro/SKILL.md) and follow the packaged guide to install memU for this host. Let me enter any credentials locally.

**Or install it yourself.** `uv tool install memu-cli` selects stable by default. With 0.11.0, run your [host's interactive installer](docs/site/hosts/index.md), e.g. `memu-codex install`. Choose Cloud ([memu.so](https://memu.so)) or [Local](#self-hosted). Enter keys only in your terminal, never in chat.

## Agent support

This matrix lists the currently tested memU integrations by operating system.

- **Memorize** — capture useful session knowledge in the background and turn it into reusable memory.
- **Retrieve** — bring relevant memory into a future task.
- **⚠️** — supported with an important limitation; see the user note.

### macOS

| Agent | Mode | Memorize | Retrieve | User note |
| --- | --- | :---: | :---: | --- |
| ChatGPT | ChatGPT(Work mode), codex and VS Code extension | ✅ | ✅ | |
| ChatGPT | Chat | ❌ | ❌ | Chat mode is not currently supported. Please use Work mode. |
| Claude Code | Desktop and CLI | ✅ | ✅ | If the selected model declines the setup steps, retry with **Opus** or another model. Sonnet 5 can occasionally do this. |
| Claude | Chat and Cowork | ❌ | ❌ | |
| Cursor | — | ✅ | ✅ | |
| OpenClaw | — | ✅ | ✅ | Retrieve support has not yet been verified. |
| Hermes Agent | — | ✅ | ✅ | |
| WorkBuddy | — | ✅ | ✅ | |

### Windows

| Agent | Mode | Memorize | Retrieve | User note |
| --- | --- | :---: | :---: | --- |
| ChatGPT | ChatGPT(Work mode), codex and VS Code extension | ✅ | ✅ | |
| ChatGPT | Chat | ❌ | ❌ | Chat mode is not currently supported. Please use Work mode. |
| Claude Code | Desktop and CLI | ✅ | ✅ | If the selected model declines the setup steps, retry with **Opus** or another model. Sonnet 5 can occasionally do this. |
| Claude | Chat and Cowork | ❌ | ❌ | |
| Cursor | — | ✅ | ✅ | |
| OpenClaw | — | ✅ | ✅ | |
| Hermes Agent | — | ✅ | ⚠️ | Use a memU version with Windows `HERMES_HOME` support; older versions may retrieve from the wrong files. |
| WorkBuddy | — | ✅ | ✅ | With Hy3, retrieval may fail. Retry with another model if this happens. |

### Linux

| Agent | Mode | Memorize | Retrieve | User note |
| --- | --- | :---: | :---: | --- |
| Codex | VS Code extension | ❌ | ✅ | |
| Claude Code | CLI | ✅ | ✅ | |
| OpenClaw | 4.23 / 7.1 | ✅ | ✅ | |

Support status reflects the current release and may change as host integrations evolve.

## How it works

![memU memory system architecture](assets/structure-v2.png)

## Automatic skill extraction

With background memorization enabled, memU can turn useful agent history into reusable Markdown skills automatically.

![How memU turns agent history into reusable skills](assets/skill-extraction.png)

1. **Capture new sessions.** The host adapter reads new session history, including messages and tool calls.
2. **Prepare self-evolve jobs.** `prepare` slices each session into a self-contained job with the paths and context the agent needs.
3. **Let the agent decide.** The agent reads related existing skills, then chooses to do nothing, patch an existing skill, or create a new one.
4. **Write readable skill Markdown.** Each skill has a name, description, and reusable workflow, including useful branches, edge cases, and pitfalls.
5. **Commit and index.** `commit` submits changed skill files through `commit_results`; memU embeds the skill name and description and stores it under the `skill` track.
6. **Retrieve it later.** On a similar future task, memU returns the relevant skill so any connected agent can use the learned workflow.

The judgment and synthesis stay inside the agent. `MemoryService` makes no LLM or chat calls; it stores, embeds, and retrieves the skill Markdown the agent prepared.

## Self-hosted

Choose Local during [setup](#quick-start) and configure SQLite or Postgres and an embedding provider. For offline embeddings, use a [local model service](docs/site/reference/configuration.md#local).

## Upgrading from Cola or generic

The Cola and generic adapters, including `memu-cola` and `memu-agent`, have been
removed. **Before upgrading**, use the previous installation to print the guide
for each integration you installed:

```sh
memu-cola docs uninstall
memu-agent docs uninstall
```

Follow the applicable guide to disable and remove that integration's scheduled
tasks and managed retrieval instructions/skills. Verify ownership before deleting
files or scheduler entries, and preserve user-edited or unrelated content. Keep
the shared memory store, `~/.memu/config.env`, and tooling needed by other hosts.
Upgrading the package does not clean up integrations; leftover tasks and retrieval
instructions will call commands that no longer exist. If already upgraded, restore
your previous package version to complete cleanup first.

## Uninstall

To uninstall memU, send this message to your agent:

> Read [https://memu.pro/SKILL.md](https://memu.pro/SKILL.md) and follow its instructions to uninstall memU.

Host removal preserves shared configuration and memory by default. Check historical schedules separately and keep `memu-cli` while other integrations still need it.

## Host adapters: memory for desktop coding agents

In 0.11.0 each [host adapter](docs/site/hosts/index.md) connects two independent flows:

- [Background memorization](docs/site/hosts/memorize.md) processes session history into reusable memory and skills.
- [Retrieval](docs/site/hosts/retrieval.md) delivers relevant context through host hooks, an extension or a plugin. Timing varies by host.

Adapters share one backend via `~/.memu/config.toml`. On first access, memU migrates legacy `config.env` when no TOML file exists and keeps the original for rollback. See [Configuration](docs/site/reference/configuration.md#file).

[SKILL.md](SKILL.md) routes agents to the installed guide's non-interactive command. After setup, [activate your host](docs/site/guide/getting-started.md#_3-follow-the-host-installation-guide) and test both flows in a real session. `<binary> doctor` checks backend access, not host execution.

## Developer integration

Use `memu memorize` to turn application-owned conversations into memory and skills.

## CLI

With memU Cloud, sign in at [memu.so](https://memu.so) to view your memory files. With a local installation, memory lives in the configured shared store — typically `~/.memu/memu.sqlite3` for local SQLite, or a Postgres DSN.

To retrieve manually, run the adapter for your host:

```bash
memu-codex retrieve "What should I remember about this project?"
# or: memu-claude-code / memu-cursor / memu-openclaw / memu-hermes / memu-workbuddy / memu-pi
```

For pi installation, extension activation, background memory behavior, and the compact
retrieval output, see [Host adapters](docs/site/hosts/index.md).

Install or invoke the CLI directly:

```bash
uv tool install memu-cli     # isolated CLI install; uv manages Python
npx memu-cli --help          # CLI via npm launcher (engine: PyPI package memu-cli)
uvx --from memu-cli memu     # CLI via uv, no install
```

## Configuration

Values resolve in order: process env → `~/.memu/config.toml` → default. Host adapters
share the configured Local or Cloud backend. See [Configuration](docs/site/reference/configuration.md)
for backend selection, environment variables, embedding settings, and storage options.
Run `<binary> doctor` to verify the connection.

For direct Python integration, see [MemoryService](docs/site/reference/service.md).

## Community contributions

Explore the community tasks ([English](docs/community/tasks.en.md) / [简体中文](docs/community/tasks.md)) and claim a task in
[issue #790](https://github.com/NevaMind-AI/memU/issues/790). Each task has a stable
link, a difficulty rating, and acceptance criteria. See [CONTRIBUTING.md](CONTRIBUTING.md)
for development and PR guidelines.

## License

Apache-2.0


<sub>Partnership Community: <a href="https://linux.do">LINUX DO</a></sub>
