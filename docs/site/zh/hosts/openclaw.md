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

安装程序会清理可识别的旧版 memU 检索指令。如果[根据标记](#uninstall)认出旧版内部钩子，安装程序会先清除 `openclaw.json` 中的 `hooks.internal.entries.memu`，再删除钩子文件，保留其他文件。升级成功后，请移除 OpenClaw 中旧的 memU 专用 cron 任务。

## 激活与验证 {#verify}

```sh
memu-openclaw doctor
memu-openclaw retrieve "一个已保存的主题"
```

这些命令用于检查后端。要验证插件是否生效，请在网关重启后询问同一主题，检查 OpenClaw 是否收到已保存的上下文。

## 卸载 {#uninstall}

使用与安装时相同的 `OPENCLAW_STATE_DIR` 运行 `memu-openclaw uninstall`，成功后重启网关。卸载也会移除旧版 memU 检索指令块和 `memu-retrieve` 技能，保留共享记忆和后端设置。

`uninstall` 和 `remove-hook` 都会先停用识别出的插件和钩子，再删除文件。旧版本也适用以下规则。

- 在 `extensions/memu/` 中，`index.js` 首行须为 memU 插件标记，且 `openclaw.plugin.json` 须声明 `"id": "memu"`。只删除这两个文件和 `package.json`。
- 在 `hooks/memu/` 中，`handler.js` 首行须为 memU 钩子标记，或者 `HOOK.md` 须与原始三行完全一致。只删除 `handler.js` 和 `HOOK.md`。

两条命令都会跳过未识别的目录和符号链接，只删除空目录。`uninstall --json` 中的 `removed` 统计移除的插件和钩子数。目录内还有其他文件时会保留目录，仍算移除成功，`retained` 会列出这些路径。若无法停用，两条命令都会保留文件并以 1 退出，JSON 结果的 `error` 会说明原因。
