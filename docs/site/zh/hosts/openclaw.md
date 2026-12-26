# OpenClaw：检索与注入

## 触发与查询 {#trigger}

`memu-openclaw install`（0.11.0）验证 `openclaw --version`，并在 `~/.openclaw/extensions/memu/` 下安装插件。插件在 `before_prompt_build` 时用提示词或其前缀查询。

## 注入时机 {#injection}

插件默认同步检索，通过 `prependContext` 为当轮返回命中内容。关闭 `recall_sync` 会跳过这次检索。

## Profile 与写入 {#recording}

始终使用同一 OpenClaw profile。`agent_end` 触发[后台记忆](memorize.md)。安装器清理可识别的旧检索指令和内部 hook。另行核查 OpenClaw cron 中的旧 memU 任务。

## 激活与验证 {#verify}

安装或卸载后执行 `openclaw gateway restart`。用 `memu-openclaw doctor` 检查后端连接，用 `memu-openclaw recall-settings` 查看同步设置。围绕一条已知记忆发消息，分别验证上下文投递和后台处理。卸载和清理 cron 的步骤见 `memu-openclaw docs uninstall`。
