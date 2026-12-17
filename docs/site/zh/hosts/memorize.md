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

`prepare` 会跳过 Claude Code 自动生成的上下文压缩摘要。摘要之后的新消息仍可用于提取记忆。

## 索引、命名与拆分规则 {#organization}

在 `prepare` 阶段，系统会从共享只读镜像生成轻量快照索引（`path | name | chars | [updated_at |] description`，最多 200 条）注入每个 `memory` 任务，既不预载全部正文，也不在 `memory/` 目录里额外生成索引文件：

- **索引只是路由线索，不是覆盖证明**：不能仅凭文件名或一句话 `description` 猜内容而直接跳过高价值会话。相关文件在 `~1,200` 字以内时先读全文再决定更新或跳过；一旦接近/超过 `~1,200` 字或属于不同作品/模块/主题，则改建同前缀兄弟文件，避免把原有文件撑爆（硬上限约 `1,500` 字）。
- **域前缀命名**：使用小写 ASCII kebab-case 并带 `<domain>-<topic>-<anchor>` 前缀（如 `proj-<project>-<area>`、`ops-<tool>-<issue>`、`lit-<work>-<focus>`、`music-<topic>`、`profile-<area>`），禁止 `misc`、`notes` 等大杂烩文件名。
- **多分支长会话拆建**：单次长对话包含 2 个以上独立可检索线索、作品或纠偏点时，拆成 2–4 个共享 `<domain>-<topic>` 前缀的聚焦兄弟文件，避免压缩成笼统摘要后丢掉关键锚点。
- **明确立场、范围限定与纠偏对**：禁止用“对比了 A 与 B”等中性表述抹平偏好，必须写清偏向结论、适用边界（仅适用于 X、不适用于 Y）以及纠偏对（`<误记> -> <正答>`）。
- **语种对齐与格式**：`name` 保持小写 ASCII kebab-case，`description` 与正文保留对话原自然语言；使用散文或单行完整陈述，不用 Markdown 表格。

## 读写分离与工作区目录结构 {#workspace}

宿主记忆与检索将 `~/.memu/` 组织为“一个跨宿主共享只读镜像 + 每次运行独立检出的临时 worktree 写区 + 各宿主独立状态目录”：

```text
~/.memu/
├── memory/                             # 【共享只读镜像】随 store 刷新，Agent 只读不写
├── skill/                              # 【共享只读镜像】技能文件镜像，Agent 只读不写
├── runs/
│   └── run-<id>/                       # 【按次隔离写区】类似独立临时 worktree；干净提交后自动回收
│       ├── .run.json
│       ├── .memory_manifest.json       # 本次 run 的哈希基线
│       ├── .resource.tmp / resources.md
│       ├── sessions/                   # 本批切片出的会话记录
│       ├── jobs/                       # 指令文件：读共享镜像，写当前 run-<id>
│       ├── memory/                     # 本次可写的记忆草稿目录
│       └── skill/                      # 本次可写的技能草稿目录
└── hosts/
    └── <host>/                         # 【宿主独立状态】会话游标、自排除列表、活跃 run 指针、锁与日志
```

- **共享只读镜像（`~/.memu/memory/`、`~/.memu/skill/`）**：按三种职责分别维护镜像缓存（store 返回 `updated_at` 时同步写入 frontmatter 与索引）：
  - **`prepare`（全量同步 + 对账裁剪）**：分页拉取全库并原子写入当前存在的文件；整轮拉取完成后，裁剪删除库中已不存在的失效镜像文件。
  - **`retrieve`（按命中增量刷新）**：只针对本次检索命中的返回文件原子刷新对应镜像，不做全盘扫描或裁剪。
  - **`commit`（提交写回 + 清空即删）**：待 `commit_results` 成功后，将本次提交的新/改内容写回共享镜像，并立即删除通过 `empty: true` + 空正文清空的 `memory` 镜像文件。任务指令要求 Agent 仅从这里只读参考，不得直接改写。
- **按次隔离写暂存区（`~/.memu/runs/run-<id>/`）**：每次 `prepare` 原子分配一个独立 `run-<id>` 目录，存放当次的 `sessions/`、`jobs/`、`.memory_manifest.json`、`.resource.tmp`、`resources.md` 以及可写的 `memory/` / `skill/` 目录。并发的 `retrieve` 或后续新 `prepare` 都不会覆盖这里的未提交修改；`verify-resources --run-id <id>` 与 `commit --run-id <id>` 可精确定位目标 run，`commit` 还会核对提交前后的文件 SHA-256，防止并发提交窗口内的新改动被误删或吞掉。无残留改动的已提交 run 目录会自动回收清理。
- **各宿主独立状态（`~/.memu/hosts/<host>/`）**：各宿主的会话游标（`.session_manifest.<host>.json`）、自排除会话、活跃 run 指针（`.bridging_active_run.<host>.json`）、工作区锁、冷却期与日志继续按宿主隔离保存。

每次运行独立暂存会话进度。连续执行两次 `prepare` 后，如果只用 `commit --run-id <id>` 提交第一次任务，下次 `prepare` 仍会选取只有第二次任务读到的新消息。先提交较新的任务，再提交较早的任务，也不会让同一份会话记录的已提交进度倒退。

可通过 `MEMU_MIRROR_DIR` 与 `MEMU_RUNS_DIR` 覆盖共享镜像或写暂存根目录（见[配置](../reference/configuration.md#environment)）。

## 触发时机与延迟 {#timing}

记忆沉淀异步执行，与[检索与注入](retrieval.md)生命周期相互独立：

- **Codex、Claude Code、pi、Hermes、Cursor、OpenClaw、WorkBuddy**：均由宿主生命周期 hook 或插件异步拉起后台 worker，受每宿主工作区锁与 30 分钟启动冷却期约束（仍保留手动执行 `prepare` / `commit` 的入口）。

后台 worker 会记录自身会话 ID 并在后续 `prepare` 扫描时跳过，防止无限递归挖掘自己。由于沉淀在后台完成，当前回合刚刚说出的内容不会立刻出现在下一次检索结果里。

## 超长会话与自动压缩处理 {#long-sessions}

宿主在长会话中会触发内部上下文压缩（例如 Pi 的 `compaction`、Claude Code 的 `compact_boundary`），或在单条日志中积累数十 MB 的 base64 截图与大段工具输出。为防止 `prepare -> self-evolve -> commit` 阶段发生 worker 上下文溢出或工具读取截断：

- **分轨清洗脱水（Dehydration）**：`memory` 轨（`<idx>.jsonl`）仅保留纯对话正文，剥离 `thinking` 推理、嵌入的工具调用/返回、base64 图片等二进制媒体及传输封装标签；`skill` 轨（`<idx>_full.jsonl`）同样剥离 `thinking` 和二进制媒体，并对超长工具参数和输出结果保留首尾截断（head+tail）。
- **预算切片与结构边界**：超大增量只在超出单窗预算时触发切分，按“压缩边界优先、用户轮次边界其次”拆分为有界窗口（`memory ~32 KB` / `skill ~45 KB`），对尚未完成的会话暂存 `partial: true` 游标，避免被后续更新的新会话遮蔽；单窗不超 `16 KB / 20 KB` 的相邻短会话则会每组最多 6 个通过 `{"memu_boundary": "session_start", ...}` 分界符折叠合并；续接切片的只读前文与压缩摘要仅注入对应 job 指令作为参考上下文，不混入 `<idx>.jsonl` 增量数据。
- **按产出组数限制 `--max-jobs`**：`--max-jobs`（默认 `10`）限定的是单轮产出的 `<idx>.jsonl` / `<idx>_full.jsonl` 组数（即最多 `2 * max_jobs + 1 = 21` 个 job 指令文件），而非原始 session 个数——当会话都很短小时一次最多可打包消化 `60` 个小会话，遇到超长会话时则先领走前 `10` 窗并靠 `partial: true` 下轮续传。
- **动态合并隔离与逐批微提交（Streaming Micro-Commit）**：hook 自动管线会将小会话批次合并放进同一次 headless worker 调用（总负载 `<= 50 KB`），而将大窗口或拆分片段自动隔离为单窗一进程；每个批次跑完即刻提交入库、刷新共享只读镜像及后续 job 的记忆索引，并推进 `.session_manifest.<host>.json` 游标。若中途异常或达到 `MEMU_MEMORIZE_BATCH_BUDGET_SECONDS`（默认 20 分钟）软预算，已完成批次保留有效、剩余窗口留待下轮续跑。若 worker 或批次提交失败，请重新执行 `prepare` 或等待下一次 hook。即使只有一个批次或从终端启动，`hook-run` 也由管线负责提交。手动 `commit` 会跳过这些工作区，显式指定其 `--run-id` 时会报错。每次手动 `prepare` 单独暂存游标，提交时只推进该 run 覆盖的轮次。

## 效果评估 {#benchmark}

这些抽取规则都在 [`XnneHangLab/memory-bench`](https://github.com/XnneHangLab/memory-bench) 上用混合对话（编程、音乐、文学聊天）实测过：

- 加上轻量索引、严格跳过规则和按主题拆分后，该记住的内容召回率从早期的 71.8 提升到 84–88，闲聊被误写进记忆的情况也从 32.7 降到了 7 左右。
- 对于几十轮、包含多个话题的长对话，拆成同前缀的多个小文件并明确写清用户的偏好结论后，多分支长对话的回忆准确率也从 53.1% 提升到了 87.5%（详见 [memory-bench#71](https://github.com/XnneHangLab/memory-bench/pull/71)）。
