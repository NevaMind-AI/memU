![memU Banner](assets/banner.png)

<div align="center">

# memU

### Some things deserve to outlive a conversation.

**Across Sessions. Across Agents. Across Devices.**

[![PyPI version](https://badge.fury.io/py/memu-cli.svg)](https://badge.fury.io/py/memu-cli)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Discord](https://img.shields.io/badge/Discord-Join%20Chat-5865F2?logo=discord&logoColor=white)](https://discord.com/invite/hQZntfGsbJ)
[![Twitter](https://img.shields.io/badge/Twitter-Follow-1DA1F2?logo=x&logoColor=white)](https://x.com/memU_ai)

<a href="https://trendshift.io/repositories/17374" target="_blank"><img src="https://trendshift.io/api/badge/repositories/17374" alt="NevaMind-AI%2FmemU | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

</div>

---

**memU is an open-source personal memory system for AI.** It helps you build a shared wiki from your conversations, so you can carry what matters to you from one session, agent, or device to another.

**[Get started →](https://docs.memu.pro/guide/getting-started.html)** · [English docs](https://docs.memu.pro/) · [中文文档](https://docs.memu.pro/zh/) · [memu.so](https://memu.so)

## 🌙 The long way home

Imagine two conversations, months apart.

**One evening in September**

> **You:** I heard that song again today. I used to take the long way home from school just so I could hear it all the way through. Headphones on, the whole city was my music video.

**The following spring**

> **You:** I went back to my hometown today. Everything looked smaller than I remembered.
>
> **AI:** Did you take the long way home?
>
> **You:** I did. It used to take a whole song. This time I was at the door before the second verse.

A playlist can tell you which song you loved. We want AI to remember why you took the long way home.

## What carries over

Sometimes it’s a line in a book and the reason you underlined it. Sometimes it’s the ending you tried three times before you put the story away.

At work, it might be the reason you ruled out a perfectly good design, or the one test that finally exposed an intermittent bug. When you pick up the thread in another tool, those details can save you a long trip back through old conversations.

## 🚀 Get started

**[Follow the installation guide](https://docs.memu.pro/guide/getting-started.html)** to set up memU with your agent or from the terminal.

[Codex](https://docs.memu.pro/hosts/codex.html) · [Claude Code](https://docs.memu.pro/hosts/claude-code.html) · [Cursor](https://docs.memu.pro/hosts/cursor.html) · [OpenClaw](https://docs.memu.pro/hosts/openclaw.html) · [Hermes](https://docs.memu.pro/hosts/hermes.html) · [WorkBuddy](https://docs.memu.pro/hosts/workbuddy.html) · [pi](https://docs.memu.pro/hosts/pi.html)

Choose where your memories live:

- ☁️ **Cloud** — Share memories across devices and browse them at [memu.so](https://memu.so).
- 🏠 **Local** — Use your own SQLite or PostgreSQL database and embedding provider.

## 🧠 How it works

Your agent [reviews recent conversations in the background](https://docs.memu.pro/hosts/memorize.html). It decides what’s worth keeping and can turn a workflow that worked well into a reusable Markdown skill.

| | Memory · What matters to you | Skill · How to put it into practice |
| --- | --- | --- |
| Writing | You like endings that leave a little unsaid. | Read the last paragraph aloud. Try cutting the sentence that explains the image. |
| Research | You prefer to read the original study. | Trace a claim back to the paper and check it against the authors’ data. |
| Engineering | Two versions of your app run side by side during deployments. | Add the new column, backfill it, and test both versions before retiring the old one. |

Agents connected to the same memory backend can [retrieve relevant memories and skills](https://docs.memu.pro/hosts/retrieval.html). A checklist you worked out with Claude Code can help Codex plan the next migration.

Your agent does the writing and revising. `MemoryService` stores, embeds, and retrieves the results without calling a chat model.

![memU memory system architecture](assets/structure-v2.png)

## For developers

- **Host integrations:** See how [host adapters](https://docs.memu.pro/hosts/) connect agents to a [shared memory backend](https://docs.memu.pro/reference/configuration.html).
- **CLI:** Use `memu memorize` to prepare conversations from your application for processing by an agent and commit the results.
- **Python API:** Use [MemoryService](https://docs.memu.pro/reference/service.html) to store and retrieve content your application prepares.

## Community contributions

Explore [community tasks](docs/community/tasks.en.md) ([简体中文](docs/community/tasks.md)) and claim one in [issue #790](https://github.com/NevaMind-AI/memU/issues/790). See [CONTRIBUTING.md](CONTRIBUTING.md) for development and PR guidelines.

## License

[Apache-2.0](LICENSE.txt)

<sub>Partnership Community: <a href="https://linux.do">LINUX DO</a></sub>
