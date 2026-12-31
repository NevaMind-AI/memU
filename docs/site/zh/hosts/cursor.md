# Cursor：检索与注入

安装 `cursor-agent`，通过 Cursor IDE 或 `cursor-agent login` 登录，然后执行：

```sh
memu-cursor install
```

安装程序检查 `cursor-agent` 和[记忆后端](../reference/configuration.md)，在 `~/.cursor/hooks.json` 中注册并验证两个钩子。新开 Cursor 会话以加载钩子。

## 触发与查询 {#trigger}

提交提示词时，`beforeSubmitPrompt` 使用提示词的前 800 个字符检索记忆。

## 注入时机 {#injection}

钩子通过 `additional_context` 将匹配结果注入当前提示词。检索超时或没有命中时，Cursor 会继续处理，不追加上下文。

## 后台记忆 {#recording}

`stop` 钩子可通过 `cursor-agent` 启动[后台记忆提取](memorize.md)。memU 读取 CLI 会话记录和 Cursor IDE 的 Composer 历史。新记忆提交后即可检索。

从旧版升级时，请在安装成功后移除系统中旧的 Cursor 专用 memU 定时任务。

## 激活与验证 {#verify}

```sh
memu-cursor doctor
memu-cursor retrieve "一个已保存的主题"
```

这些命令用于检查后端。要验证钩子是否生效，请在新会话中询问同一主题，检查 Cursor 是否收到已保存的上下文。
