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

memU gives your agents a shared wiki of your preferences, project decisions, and workflows. Pick up a task in a new session or switch agents without explaining the same context again.

## Get started

**[Getting started](https://docs.memu.pro/guide/getting-started.html)** · [English docs](https://docs.memu.pro/) · [中文文档](https://docs.memu.pro/zh/)

Choose **Cloud** to share memories across devices through [memu.so](https://memu.so), or **Local** to use your own SQLite or Postgres database and embedding provider.

Choose your host: [Codex](https://docs.memu.pro/hosts/codex.html) · [Claude Code](https://docs.memu.pro/hosts/claude-code.html) · [Cursor](https://docs.memu.pro/hosts/cursor.html) · [OpenClaw](https://docs.memu.pro/hosts/openclaw.html) · [Hermes](https://docs.memu.pro/hosts/hermes.html) · [WorkBuddy](https://docs.memu.pro/hosts/workbuddy.html) · [pi](https://docs.memu.pro/hosts/pi.html)

## How it works

- **Remember decisions.** Your agent [reviews recent conversations in the background](https://docs.memu.pro/hosts/memorize.html) and saves useful context, such as why your team chose a database.
- **Reuse workflows.** Your agent can turn a procedure that worked, such as a release checklist, into a Markdown skill and refine it over time.
- **Recall relevant context.** Agents that share a memory backend can [retrieve memories and skills](https://docs.memu.pro/hosts/retrieval.html) for similar tasks. Each host determines when retrieval runs.

![memU memory system architecture](assets/structure-v2.png)

## For developers

Use `memu memorize` to turn conversations from your application into memories and skills. For direct Python integration, see the [MemoryService API](https://docs.memu.pro/reference/service.html) and [configuration reference](https://docs.memu.pro/reference/configuration.html).

## Community contributions

Explore the community tasks ([English](docs/community/tasks.en.md) / [简体中文](docs/community/tasks.md)) and claim a task in
[issue #790](https://github.com/NevaMind-AI/memU/issues/790). Each task has a stable
link, a difficulty rating, and acceptance criteria. See [CONTRIBUTING.md](CONTRIBUTING.md)
for development and PR guidelines.

## License

Apache-2.0


<sub>Partnership Community: <a href="https://linux.do">LINUX DO</a></sub>
