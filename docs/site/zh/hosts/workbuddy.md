# WorkBuddy：检索与注入

## 触发与查询 {#trigger}

`memu-workbuddy install`（0.11.0）验证 `codebuddy --version`（自定义可执行文件用 `--agent PATH`），在 `~/.workbuddy-ai/settings.json` 或 `~/.workbuddy/settings.json` 中注册 `UserPromptSubmit` 和 `Stop`。检索 hook 使用提示词或其前缀查询。

## 注入时机 {#injection}

`UserPromptSubmit` 默认同步检索，通过 `additionalContext` 为当轮返回命中内容。关闭 `recall_sync` 会跳过这次检索。

## 迁移与写入 {#recording}

安装器清理 `SOUL.md` 和 `MEMORY.md` 中受管的旧指令。`Stop` 通过 CodeBuddy 触发[后台记忆](memorize.md)。核查 WorkBuddy 中旧的 memU 自动化，避免重复处理。

## 激活与验证 {#verify}

使用桌面端登录状态，或在本机配置 `CODEBUDDY_API_KEY`。重启 WorkBuddy 或开启新会话。用 `memu-workbuddy doctor` 检查后端连接，用 `memu-workbuddy recall-settings` 查看同步设置。围绕一条已知记忆发消息，分别验证上下文投递和后台处理。按 `memu-workbuddy docs uninstall` 卸载后，重启或开启新会话。
