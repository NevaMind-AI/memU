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

## Why memU?

memU gives your agents a shared wiki of preferences, project decisions, and workflows. When you switch agents, you can build on earlier work without repeating the whole conversation.

## Get started

**[Getting started](https://docs.memu.pro/guide/getting-started.html)** · [English docs](https://docs.memu.pro/) · [中文文档](https://docs.memu.pro/zh/)

- **Cloud:** Share memories across devices through [memu.so](https://memu.so).
- **Local:** Use your own SQLite or Postgres database and embedding provider.

Choose your host: [Codex](https://docs.memu.pro/hosts/codex.html) · [Claude Code](https://docs.memu.pro/hosts/claude-code.html) · [Cursor](https://docs.memu.pro/hosts/cursor.html) · [OpenClaw](https://docs.memu.pro/hosts/openclaw.html) · [Hermes](https://docs.memu.pro/hosts/hermes.html) · [WorkBuddy](https://docs.memu.pro/hosts/workbuddy.html) · [pi](https://docs.memu.pro/hosts/pi.html)

## How it works

Suppose you work through a database migration with Claude Code. Your host agent [reviews the session in the background](https://docs.memu.pro/hosts/memorize.html) and decides what to save:

- **Memory — the constraint:** Migrations must stay backward compatible because two versions of the app run side by side during deployment.
- **Skill — the procedure:** Add the new column, backfill it, and test both app versions against the updated schema. The agent can reuse and refine this Markdown checklist.

Later, you ask Codex to rename a column. If it shares the same memory backend, Codex can [retrieve the constraint and checklist](https://docs.memu.pro/hosts/retrieval.html) and propose a staged migration instead of renaming the column in place. Retrieval timing varies by host.

The host agent writes the memories and skills. `MemoryService` stores, embeds, and retrieves them without calling a chat model.

![memU memory system architecture](assets/structure-v2.png)

## For developers

- **Host integrations:** [Host adapters](https://docs.memu.pro/hosts/) connect your agent to a [memory backend](https://docs.memu.pro/reference/configuration.html).
- **CLI:** Use `memu memorize` to turn conversations from your application into memories and skills.
- **Python API:** Call [MemoryService](https://docs.memu.pro/reference/service.html) directly to store and retrieve content your application prepares.

## Community contributions

Explore the community tasks ([English](docs/community/tasks.en.md) / [简体中文](docs/community/tasks.md)) and claim a task in
[issue #790](https://github.com/NevaMind-AI/memU/issues/790). Each task has a stable
link, a difficulty rating, and acceptance criteria. See [CONTRIBUTING.md](CONTRIBUTING.md)
for development and PR guidelines.

## License

Apache-2.0


<sub>Partnership Community: <a href="https://linux.do">LINUX DO</a></sub>
