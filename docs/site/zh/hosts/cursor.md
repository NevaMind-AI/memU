# Cursor：检索与注入

## 触发与查询 {#trigger}

Cursor 使用各项目根目录的 `AGENTS.md` 指令。配置后端后，按 `memu-cursor docs install` 操作；在项目根目录执行 `memu-cursor install-instruction` 安装托管块。需要记忆的每个项目都要安装，其他没有该块的 checkout 不会自动继承。

加载后的指令要求 Agent 回答前检索。Agent 根据用户请求形成聚焦查询，通过普通命令工具执行 `memu-cursor retrieve "<query>"`。memU 不会为 Cursor 注册自动逐输入检索 hook，该路径也不使用可选的 hook 查询提取器。

## 注入时机 {#injection}

retrieve 命令完成后，工具输出进入上下文。Agent 在组织或继续回答前使用相关结果，仅在摘要不足时读取返回的路径。内容遵循[共享结果格式](retrieval.md#results)，空结果时正常继续。

这一流程依赖 Cursor 加载项目 `AGENTS.md`，且 Agent 遵循其中指令。仅安装后台调度不会提供检索指令。

## 写入独立运行 {#recording}

安装指南通过 standalone `cursor-agent` CLI 配置 bridging 任务来处理会话历史。该任务按配置的计划写入记忆，不向当前对话注入上下文。新对话内容只有在处理和提交完成后才能检索。

对于受支持的 Cursor 本地会话，memU 按会话中保存的提交顺序读取。IDE 和独立 Agent 窗口显示同一会话时，memU 只处理一次。

对于原生会话，memU 会等完整回复保存后再处理。没有回复钩子时，memU 会核对成功的结束通知和保存的会话。没有收到结束通知时，memU 会把回复钩子报告的内容与已保存的回复核对。取消或失败的轮次会被跳过。完成证据不足的轮次会继续等待，后面已确认的轮次仍可处理。升级后重新运行 Cursor 安装命令可以注册回复钩子。

编辑并重新发送较早的消息后，JSONL 文件的行数可能不变或减少。对于没有时间戳和轮次编号的记录，即使钩子通知缺失，memU 也能根据成功的结束标记识别新提问。如果你主动改回以前的偏好，memU 会核对重新提交前可见的对话，避免将旧记录重放误判为新提交。

如果记录没有结束标记，仅凭停止通知无法确认回复是否完整。memU 会将已保存的文本与回复钩子的内容或 Cursor 本地存储中对应的完整回复核对。在编辑后切换到原生会话存储时，memU 会根据上次确认的问答或新的提交记录确定读取位置。

如果原生会话的两种完成通知都缺失，只有在用户提问和最终回复能在两边唯一匹配时，memU 才会采信 JSONL 中的成功结束标记。

## 激活与验证 {#verify}

```sh
memu-cursor doctor
memu-cursor retrieve "已保存的主题"
memu-cursor install-instruction --dry-run
```

在目标项目中执行。检查 `AGENTS.md` 只有一个 memU 托管块，用户内容保留完整。开启新的项目会话，询问已知记忆，确认真实 retrieve 工具调用和结果使用。手动检索只能证明后端可访问，不能证明 Cursor 已加载指令。

配置见[配置参考](../reference/configuration.md)，完整安装及调度前提通过 `memu-cursor docs install` 查看。
