# WorkBuddy：检索与注入

通过 WorkBuddy 登录，或为 `codebuddy` 设置 `CODEBUDDY_API_KEY`，然后执行：

```sh
memu-workbuddy install
```

安装程序检查 `codebuddy`（或通过 `--agent PATH` 指定的可执行文件）和[记忆后端](../reference/configuration.md)，在 `~/.workbuddy-ai/settings.json` 或 `~/.workbuddy/settings.json` 中注册并验证两个钩子。重启 WorkBuddy 或新开会话以加载钩子。

## 触发与查询 {#trigger}

提交提示词时，`UserPromptSubmit` 使用提示词的前 800 个字符检索记忆。

## 注入时机 {#injection}

钩子通过 `hookSpecificOutput.additionalContext` 将匹配结果注入当前提示词。检索超时或没有命中时，WorkBuddy 会继续处理，不追加上下文。

## 迁移与写入 {#recording}

`Stop` 钩子可通过 `codebuddy` 启动[后台记忆提取](memorize.md)。新记忆提交后即可检索。

安装程序会移除可识别的旧版 memU 托管指令块。升级成功后，请移除 WorkBuddy 中旧的 memU 专用自动化任务。

## 激活与验证 {#verify}

```sh
memu-workbuddy doctor
memu-workbuddy retrieve "一个已保存的主题"
```

这些命令用于检查后端。要验证钩子是否生效，请在新会话中询问同一主题，检查 WorkBuddy 是否收到已保存的上下文。
