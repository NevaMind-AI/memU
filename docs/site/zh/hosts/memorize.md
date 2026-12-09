# 记忆沉淀与抽取

后台记忆通过共享的 `prepare -> self-evolve -> commit` 管线，将近期的宿主对话沉淀为持久文件。宿主侧使用自身配置的模型和工具完成抽取整理，`MemoryService` 本身仍只调用 Embedding。

## 记忆什么（三轨产出） {#tracks}

每次同步周期最多会写入三条轨道：

- **`memory/`（用户记忆）**：跨会话可复用的用户个人事实——包括工程架构决策、高频踩坑记录、文学/影视/音乐等审美品味、个人背景与工作习惯、沟通偏好，以及用户明确给出的纠偏。
- **`skill/`（可复用工作流）**：从包含工具调用的完整会话记录中提炼的可重复操作流程与排障套路。
- **`resources`（工作区资源）**：会话期间创建或修改过的文件路径及一句摘要，由 skill 任务记录并在提交前核验。Cloud 后端暂不持久化或检索工作区资源。

## 什么会被跳过 {#noop}

抽取模板包含严格的 **`no-op` 门控**，避免把一次性闲聊写进记忆库：

- **纯客观问答与常规执行**：1–2 轮纯事实问答、语法/API 查询、剧情或背景简介检索，以及没有体现个人立场、打断纠偏、个人经历或可复用约束的常规执行——哪怕对话提到了记忆库里已有的项目或作品，也必须跳过（`no-op`）。
- **显式清空规则**：删除磁盘上的本地文件不会清除后端记忆。要主动清空一条记忆，需保留 frontmatter 中的 `name`/`description`、写入 `empty: true` 并保持正文为空；`commit` 成功后会清理空标记和对应镜像。

## 索引、命名与拆分规则 {#organization}

在 `prepare` 阶段，系统会向每个 `memory` 任务注入轻量快照索引（`path | name | chars | description`，最多 200 条），既不预载全部正文，也不在 `memory/` 目录里额外生成索引文件：

- **索引只是路由线索，不是覆盖证明**：不能仅凭文件名或一句话 `description` 猜内容而直接跳过高价值会话。相关文件在 `~1,200` 字以内时先读全文再决定更新或跳过；一旦接近/超过 `~1,200` 字或属于不同作品/模块/主题，则改建同前缀兄弟文件，避免把原有文件撑爆（硬上限约 `1,500` 字）。
- **域前缀命名**：使用小写 ASCII kebab-case 并带 `<domain>-<topic>-<anchor>` 前缀（如 `proj-<project>-<area>`、`ops-<tool>-<issue>`、`lit-<work>-<focus>`、`music-<topic>`、`profile-<area>`），禁止 `misc`、`notes` 等大杂烩文件名。
- **多分支长会话拆建**：单次长对话包含 2 个以上独立可检索线索、作品或纠偏点时，拆成 2–4 个共享 `<domain>-<topic>` 前缀的聚焦兄弟文件，避免压缩成笼统摘要后丢掉关键锚点。
- **明确立场、范围限定与纠偏对**：禁止用“对比了 A 与 B”等中性表述抹平偏好，必须写清偏向结论、适用边界（仅适用于 X、不适用于 Y）以及纠偏对（`<误记> -> <正答>`）。
- **语种对齐与格式**：`name` 保持小写 ASCII kebab-case，`description` 与正文保留对话原自然语言；使用散文或单行完整陈述，不用 Markdown 表格。

## 触发时机与延迟 {#timing}

记忆沉淀异步执行，与[检索与注入](retrieval.md)生命周期相互独立：

- **Codex、Claude Code、pi、Hermes**：由宿主 hook 异步拉起后台 worker，受每宿主工作区锁和 30 分钟冷却期控制。
- **Cursor、OpenClaw、WorkBuddy**：通过配置好的定时任务或显式执行 `prepare` / `commit` 处理已完成会话。

后台 worker 会记录自身会话 ID 并在后续 `prepare` 扫描时跳过，防止无限递归挖掘自己。由于沉淀在后台完成，当前回合刚刚说出的内容不会立刻出现在下一次检索结果里。

## Benchmark 实证评估 {#benchmark}

这套索引机制与抽取规则已在 [`XnneHangLab/memory-bench`](https://github.com/XnneHangLab/memory-bench) 的 **StoryTalk + Coding + Music 混排数据集**上完成消融验证（本地 Ollama `bge-m3` 向量检索 + `deepseek-flash` / `deepseek-v4.1-flash`）：

- **轻量索引、`no-op` 门控与域前缀拆分**（[Epoch 1 消融](https://github.com/XnneHangLab/memory-bench)）：相比早期无索引 Prompt（Positive `71.8`、Negative 误写 `32.7`），引入轻量索引、严格 `no-op` 门控、`<domain>-<topic>-<anchor>` 命名及 `~1,200` 字软上限拆分后，Positive 提升至 **`88.4`**，Negative 误写降至 **`6.9`**（平均召回 `877` token）。
- **多文件拆建与明确立场规则**（[`memory-bench#71`](https://github.com/XnneHangLab/memory-bench/pull/71)）：在 52 场对话的 Epoch 2 全量评测（`v0.7` → `v0.7.1`）中，综合 Positive 从 `79.0` 升至 **`84.3`**（34 轮多分支长会话 `MAR-*` 从 `53.1%` 升至 **`87.5%`**），白盒无依据误写入率（`N1`）从 `25.6%` 降至 **`7.7%`**。
