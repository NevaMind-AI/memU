# OpenClaw：检索与注入

安装 memU 原生插件，安装成功后重启网关：

```sh
memu-openclaw install
openclaw gateway restart
```

安装程序检查 `openclaw` 和[记忆后端](../reference/configuration.md)，默认将插件安装到 `~/.openclaw/extensions/memu/` 并验证插件配置。若使用 `OPENCLAW_STATE_DIR`，请确保安装程序和网关使用同一目录。

## 触发与查询 {#trigger}

OpenClaw 构建提示词前，插件响应 `before_prompt_build` 事件，使用提示词的前 800 个字符检索记忆。

## 注入时机 {#injection}

插件通过 `prependContext` 将匹配结果注入当前轮次。检索超时或没有命中时，OpenClaw 会继续处理，不追加上下文。

## 迁移与写入 {#recording}

`agent_end` 事件可启动[后台记忆提取](memorize.md)。新记忆提交后即可检索。

安装程序会清理可识别的旧版 memU 检索指令和旧版内部钩子。升级成功后，请移除 OpenClaw 中旧的 memU 专用 cron 任务。

## 激活与验证 {#verify}

```sh
memu-openclaw doctor
memu-openclaw retrieve "一个已保存的主题"
```

这些命令用于检查后端。要验证插件是否生效，请在网关重启后询问同一主题，检查 OpenClaw 是否收到已保存的上下文。
