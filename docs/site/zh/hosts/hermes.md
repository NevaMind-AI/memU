# Hermes：检索与注入

## 触发与查询 {#trigger}

`memu-hermes install` 会在当前 Hermes profile 中注册并批准两个原生 shell hook：`pre_llm_call`（`memu-hermes prompt-hook`，负责自动检索）和 `on_session_end`（`memu-hermes memorize-hook`，负责后台记忆写入），并将精确的命令条目写入 `shell-hooks-allowlist.json`。安装同时会自动清理已校验归属的旧 `SOUL.md` 托管块、`skills/memu-retrieve` 以及旧版 `memu-memory` 插件。

开启新 Hermes 会话以加载 hook（如果移除了旧插件，还需重启正在运行的 Hermes 进程）。`HERMES_HOME` 选择 profile；未设置时，Windows 默认 `%LOCALAPPDATA%\hermes`，Linux/macOS 默认 `~/.hermes`，平台默认路径还会应用 `HERMES_DATA_DIR_SUFFIX`。

查询提取自当前 `user_message` 前缀（最多 800 个字符），按 200 个非空白字符分界划分为 `short` 或 `long`。在工具调用循环内共享同一 `turn_id` 的重复 `pre_llm_call` 会自动去重，确保每个用户回合至多触发一次检索。

## 注入时机与 `recall_sync` {#injection}

`hosts.hermes.recall_sync`（`MEMU_HERMES_RECALL_SYNC`）控制 `pre_llm_call` 是否阻塞当前回合：

- **`recall_sync = false`（默认）**：参考 Hindsight 的异步预取模式，hook 绝不阻塞当前回合等待网络或 Embedding 调用。第 `N` 轮立即消费并注入上一轮后台预取好的缓存上下文（会标注为上一轮提示词的预取结果，主题切换时由 Agent 忽略），同时为当前第 `N` 轮拉起分离的后台 `prefetch` worker。
- **`recall_sync = true`**：在 `~/.memu/config.toml` 中设置 `[hosts.hermes] recall_sync = true` 或环境变量 `MEMU_HERMES_RECALL_SYNC=true`，hook 会同步等待最多 40 秒并在本次 LLM 调用前直接注入当轮检索结果。

两种模式下，Hermes 都只把 hook 返回的上下文注入外发 API 副本，不会把伪造回合写进持久会话历史。空输入、worker 自排除会话、`MEMU_BRIDGING_RUN` 或异常情况均 fail-open 返回 `{}`。结果结构遵循[共享结果格式](retrieval.md#results)。

## 写入独立运行 {#recording}

`on_session_end` shell hook 会在成功完成、未失败且未中断的回合结束后拉起分离的记忆 worker。处理受工作区锁和 30 分钟冷却期约束；worker 会话 ID 会被后续回调和扫描排除，后台处理仍需要可用的无头 Hermes 模型访问。该 hook 只负责写入记忆，不注入检索上下文。

恢复旧会话后使用 `/branch`（或 `/fork`）时，memU 会核对分支开头的消息及其原始时间戳。与父会话中已处理记录匹配的部分会在记忆和技能提取时跳过。新消息和无法确认来源的历史消息仍会保留。

## 激活与验证 {#verify}

```sh
memu-hermes doctor
memu-hermes recall-settings
memu-hermes retrieve "已保存的主题"
```

开启新会话，连续发送两条与已知记忆相关的消息（或开启 `MEMU_HERMES_RECALL_SYNC=true` 测试当轮同步注入），并检查 `~/.memu/hosts/hermes/log/hooks/retrieve/`（或自定义 `--base-dir`）。核对 `status`（`prefetch_scheduled`、`prefetched_context_returned` 或 `context_returned`）、`recall_sync`、`counts` 和 `turn_id`。如果移除了旧 memU 插件，需重启运行中的 Hermes 进程。

配置见[配置参考](../reference/configuration.md)，profile、生命周期和迁移细节通过 `memu-hermes docs install` 查看。
