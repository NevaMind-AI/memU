# Cursor：检索与注入

## 触发与查询 {#trigger}

确保 PATH 中有 `cursor-agent`，再运行 `memu-cursor install`（0.11.0）。安装器验证 `cursor-agent --version`，在 `~/.cursor/hooks.json` 中注册 `beforeSubmitPrompt` 和 `stop`。检索 hook 使用提示词或其前缀查询。

## 注入时机 {#injection}

`beforeSubmitPrompt` 默认同步搜索，通过 `additional_context` 为当轮返回命中内容。关闭 `recall_sync` 会跳过这次检索。

## 写入独立运行 {#recording}

`stop` 触发[后台记忆](memorize.md)，读取 CLI 会话记录和 IDE Composer 历史。核查旧的系统定时任务，避免重复处理。

## 激活与验证 {#verify}

通过 Cursor IDE 或 `cursor-agent login` 登录，再开新会话。用 `memu-cursor doctor` 检查后端连接，用 `memu-cursor recall-settings` 查看同步设置。围绕一条已知记忆发消息，分别检查上下文投递和后台处理。

卸载时使用相同的 `CURSOR_HOME`，按 `memu-cursor docs uninstall` 操作。若还需清理旧项目指令，执行 `memu-cursor uninstall --path <project>/AGENTS.md`。开启新会话以卸载 hook。
