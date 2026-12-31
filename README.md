![memU Banner](assets/banner.png)

<div align="center">

# memU

### Personal memory for AI agents.

**Across Sessions. Across Agents. Across Devices.**

[![PyPI version](https://badge.fury.io/py/memu-cli.svg)](https://badge.fury.io/py/memu-cli)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Discord](https://img.shields.io/badge/Discord-Join%20Chat-5865F2?logo=discord&logoColor=white)](https://discord.com/invite/hQZntfGsbJ)
[![Twitter](https://img.shields.io/badge/Twitter-Follow-1DA1F2?logo=x&logoColor=white)](https://x.com/memU_ai)

<a href="https://trendshift.io/repositories/17374" target="_blank"><img src="https://trendshift.io/api/badge/repositories/17374" alt="NevaMind-AI%2FmemU | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

[Get Started](https://docs.memu.pro/guide/getting-started.html) · [Documentation](https://docs.memu.pro/) · [中文文档](https://docs.memu.pro/zh/) · [memU Cloud](https://memu.so)

</div>

---

## What is memU?

**memU is an open-source personal memory system that helps AI agents remember your preferences, accumulate knowledge, and learn from experience.**

It organizes information from your conversations into an evolving wiki of memories and reusable skills. Agents connected to the same memory backend can draw on what you've learned across sessions, tools, and devices.

Whether you're exploring a new subject, writing a novel, or building software, you can pick up where you left off.

memU is not related to MEmu, the Android emulator for PC.

## Why memU?

| Feature | Description |
| --- | --- |
| 🧠 **Long-term Memory** | Retain personal preferences, experiences, knowledge, and decisions beyond individual conversations. |
| 📚 **Memory as a Wiki** | Organize and refine knowledge over time as new information becomes available. |
| 🛠️ **Skill Extraction** | Turn successful workflows and past experience into reusable Markdown skills. |
| 🔄 **Cross-Agent Memory** | Share memories and skills across supported agents through a common backend. |
| ⚡ **Agent-Driven Architecture** | Use your existing agent to curate memories, with an embedding-only local memory service. |
| 🏠 **Flexible Storage** | Choose managed Cloud storage or your own SQLite or PostgreSQL database. |

## When to use memU

| Your situation | Good fit |
| --- | --- |
| You switch between several coding agents and want one shared memory | memU |
| You build an app with many end users, each with their own memory | Mem0 or a similar memory API |
| You need to know which facts were true at which time | A temporal graph such as Graphiti |
| You use one coding agent on one machine | Its built-in memory |

## Use Cases

- **Personal AI Assistants** — Remember your interests, routines, preferences, and ongoing plans.
- **Learning & Research** — Build on previous discussions, connect related concepts, and keep track of open questions.
- **Creative Writing** — Maintain character backgrounds, narrative decisions, and writing preferences across drafts.
- **Software Engineering** — Carry architecture decisions, debugging experience, and development workflows across coding agents.

## 🚀 Quick Start

Integrate memU with your preferred AI agent. Follow the [installation guide](https://docs.memu.pro/guide/getting-started.html) for agent-assisted or manual setup.

**Supported Agents**

[Codex](https://docs.memu.pro/hosts/codex.html) · [Claude Code](https://docs.memu.pro/hosts/claude-code.html) · [Cursor](https://docs.memu.pro/hosts/cursor.html) · [OpenClaw](https://docs.memu.pro/hosts/openclaw.html) · [Hermes](https://docs.memu.pro/hosts/hermes.html) · [WorkBuddy](https://docs.memu.pro/hosts/workbuddy.html) · [pi](https://docs.memu.pro/hosts/pi.html)

| Backend | Storage | Best for |
| --- | --- | --- |
| ☁️ **Cloud** | Managed by memU | Getting started quickly and sharing memories across devices |
| 🏠 **Local** | SQLite or PostgreSQL | Managing your own storage and choosing a local or hosted embedding provider |

## How It Works

memU builds long-term memory around two complementary concepts: **Memory** and **Skill**.

| | Memory | Skill |
| --- | --- | --- |
| **Purpose** | What to remember | How to do something |
| **Personal** | Your dietary preferences | How to prepare your weekly meal plan |
| **Writing** | Your preferred writing style | How to revise a draft in that style |
| **Research** | Your research interests and findings | How to evaluate and organize sources |
| **Engineering** | Your project's architecture decisions | How to perform a safe database migration |

### Agent-driven Memory

Your agent handles the reasoning. memU handles the memory infrastructure.

- **Memorize** — Your agent reviews recent conversations and organizes relevant information into memories and skills.
- **Retrieve** — memU finds relevant memories and skills for your agent to use in future interactions.
- **Refine** — Your agent can update existing knowledge as preferences, decisions, and experience evolve.

The local `MemoryService` handles storage, embeddings, and retrieval without requiring a separate chat model for generation.

![memU memory system architecture](assets/structure-v2.png)

[Memorization](https://docs.memu.pro/hosts/memorize.html) · [Retrieval](https://docs.memu.pro/hosts/retrieval.html) · [Configuration](https://docs.memu.pro/reference/configuration.html)

## For Developers

- **Host Integrations** — Connect AI agents through [host adapters](https://docs.memu.pro/hosts/).
- **CLI** — Build custom memorization workflows with `memu memorize`.
- **Python API** — Integrate [MemoryService](https://docs.memu.pro/reference/service.html) into your own applications.

## Community contributions

Explore [community tasks](docs/community/tasks.en.md) ([简体中文](docs/community/tasks.md)) and claim one in [issue #790](https://github.com/NevaMind-AI/memU/issues/790). See [CONTRIBUTING.md](CONTRIBUTING.md) for development and PR guidelines.

## License

[Apache-2.0](LICENSE.txt)

<sub>Partnership Community: <a href="https://linux.do">LINUX DO</a></sub>
