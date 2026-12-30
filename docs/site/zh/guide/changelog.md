# 更新日志

`memu-cli` 稳定版按 PyPI 首次上传日期（UTC）倒序排列。[下载、完整公告和预发布版](https://github.com/NevaMind-AI/memU/releases) · [旧版 `memu-py`](#memu-py)

## 0.11.0 · <time>2026-12-30</time>

[PyPI](https://pypi.org/project/memu-cli/0.11.0/) · [GitHub Release](https://github.com/NevaMind-AI/memU/releases/tag/memu-cli-v0.11.0) · [SKILL.md](https://docs.memu.pro/skills/0.11.0/SKILL.md)

- Codex、Claude Code、pi、Hermes、Cursor、OpenClaw 和 WorkBuddy 共用一份按版本发布的安装指南。Agent 会识别当前宿主，默认复用共享后端，仅在配置不全时才询问你选择 Cloud 还是 Local。
- 后台记忆抽取会逐批保存长会话。若第二批失败，第一批已经保存，下次从第二批继续。
- 若 `~/.memu/config.toml` 不存在，memU 会在首次使用时自动迁移 `config.env` 并保留原文件。迁移后请编辑 TOML 文件。
- Codex、Claude Code 和 pi 的钩子默认只用提示词的前 800 个字符检索。如需让宿主模型从 801–32,000 个字符的提示词中提取查询，请在 `config.toml` 的 `[retrieval]` 下设置 `extract_query = true`。这可能产生模型调用费用。

**破坏性变更：宿主 CLI 已移除 `docs` 命令组。** 0.10.0 的 `docs install` 和 `docs uninstall` 只打印指南。升级前请检查调用这些命令的自动化脚本。升级无需先卸载。

- **只查说明**：请阅读 0.11.0 的 `SKILL.md` 并更新本地缓存。以 Codex 为例，可用 `memu-codex install --help` 或 `memu-codex uninstall --help` 查看选项。
- **确认要修改宿主设置时**，运行 `memu-codex install` 安装 Codex 集成，或运行 `memu-codex uninstall` 移除该集成。

## 0.10.0 · <time>2026-08-05</time>

[PyPI](https://pypi.org/project/memu-cli/0.10.0/) · [GitHub Release](https://github.com/NevaMind-AI/memU/releases/tag/memu-cli-v0.10.0) · [SKILL.md](https://docs.memu.pro/skills/0.10.0/SKILL.md)

- 修复客户端事件静默丢失的问题。CLI 命令和配置无需调整。
- **使用原始事件数据的用户**请更新解析器和仪表盘以识别新事件名，并从 `context` 读取环境和会话字段（[#621](https://github.com/NevaMind-AI/memU/pull/621)）。每种操作及其结果现在都有独立的事件名。
- `retrieve` 现在会尝试立即上报事件。

## [0.9.0](https://pypi.org/project/memu-cli/0.9.0/) · <time>2026-08-04</time>

- 新增客户端生命周期事件上报，默认启用。设置 `MEMU_TELEMETRY=0` 可关闭。
- OpenClaw 除了读取 JSONL 对话记录，还可读取各 Agent 的 SQLite 会话库。
- 定时记忆抽取会跳过任务自身的会话。
- 修复 PostgreSQL 重复查询导致缓存片段重复的问题。
- 避免 cron 截断过长的抽取提示词。

## [0.8.0](https://pypi.org/project/memu-cli/0.8.0/) · <time>2026-07-27</time>

- 新增 Cola 适配器。
- 卸载单个宿主时会一并移除其检索技能，不影响其他宿主。
- 提交任务后清理临时文件。
- 没有资源的会话不再生成空的资源任务。

## [0.7.0](https://pypi.org/project/memu-cli/0.7.0/) · <time>2026-07-26</time>

- 在 Windows 上安装和验证计划任务时，改用 UTF-8 读取子进程输出，修复解码错误。
- WorkBuddy 现在将检索指令写入 `SOUL.md`。

## [0.6.0](https://pypi.org/project/memu-cli/0.6.0/) · <time>2026-07-26</time>

- **Python API：请调整 `list_all_recall_files` 的调用方式**以处理分页。将 `next_cursor` 作为下一次调用的 `cursor`，直到 `next_cursor` 为 `null`（[#580](https://github.com/NevaMind-AI/memU/pull/580)）。
- CLI 命令 `memu list-files` 会自动翻页，读取全部文件。
- 最低 Python 版本降至 3.11，构建不再需要 Rust。
- 宿主指令模板和指南支持自动更新。
- Cursor 支持 Windows 任务计划程序。
- Hermes 现在直接接收检索指令。

## [0.5.0](https://pypi.org/project/memu-cli/0.5.0/) · <time>2026-07-24</time>

- **使用自定义查询的用户**请在升级前对照[新表结构](https://github.com/NevaMind-AI/memU/pull/542)检查查询。`category` 更名为 `recall_file`，移除了文件与资源的关联表。
- 设置 `MEMU_MEMORY_MODE=cloud` 即可通过同一套 CLI 命令使用云端记忆，默认仍使用本地存储。
- 各宿主的工作文件相互隔离，避免并发记忆任务互相覆盖。
- 重新提交召回文件时会更新描述。

## [0.4.0](https://pypi.org/project/memu-cli/0.4.0/) · <time>2026-07-23</time>

- 新增 WorkBuddy 支持。
- 为 Codex、Claude Code、Hermes 和 OpenClaw 提供检索技能。
- 会话游标和快照改在提交时更新，不再在准备阶段推进，任务中断后可以重试同一批消息。
- 修复嵌入结果解包问题。
- 本地回环地址的嵌入请求不再经过代理。
- 修复 Windows 管道输出问题。

## [0.3.0](https://pypi.org/project/memu-cli/0.3.0/) · <time>2026-07-15</time>

- 新增 Claude Code、Cursor、OpenClaw 和 Hermes 适配器。其他 Agent 可使用 `memu-agent`。
- 新增 `SKILL.md`，作为由 Agent 引导安装的统一入口。

## [0.2.0](https://pypi.org/project/memu-cli/0.2.0/) · <time>2026-07-15</time>

- [`MemoryService` 精简为三个操作](https://github.com/NevaMind-AI/memU/pull/485)：`list_all_recall_files`、`progressive_retrieve` 和 `commit_results`。对应的 CLI 命令为 `memu list-files`、`memu retrieve` 和 `memu commit`。
- 优先使用 `MEMU_EMBED_PROVIDER` 选择嵌入服务，未设置时仍会读取 `MEMU_LLM_PROVIDER`。

## [0.1.0](https://pypi.org/project/memu-cli/0.1.0/) · <time>2026-07-15</time>

- `memu-cli` 首次在 PyPI 发布，提供 `memu` 命令和 `memu-codex` 适配器。

## 旧版记录：memu-py {#memu-py}

`memu-py` 已停止维护，[v1.5.1 为最终版本](https://github.com/NevaMind-AI/memU/releases/tag/v1.5.1)。更早的变更见[历史更新日志](https://github.com/NevaMind-AI/memU/blob/v1.5.1/CHANGELOG.md)。

2026 年 7 月 15 日，memU [改用 `memu-cli` 发行包](https://github.com/NevaMind-AI/memU/pull/495)，版本号从 0.1.0 独立起算。新架构由 Agent 决定记住什么，记忆服务只使用嵌入模型，不再调用对话模型。

**从 `memu-py` 迁移？** 请在新环境中安装 `memu-cli`，或先卸载 `memu-py`。两个包都提供 `memu` 模块。
