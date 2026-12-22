# 路线图

## 性能：Memorize {#performance}

**已交付。** [Memorize](./hosts/memorize.md#tracks) 针对 Memory 和 Skill 两条轨道分别压缩会话记录，将长会话切分成多个窗口，再根据文本量[动态分批处理](./hosts/memorize.md#long-sessions)。

**下一步。** 我们计划借助独立项目 [Memory Bench](https://xnnehanglab.github.io/memory-bench/) 建立可复现的基线。对话切换话题后，Memorize 能否保留之前的重要信息？无关消息会不会干扰记忆沉淀？我们也会同时记录耗时和 token 成本。

## 产品 {#product}

**下一步。** 在一处查看所有已安装宿主的状态，了解哪些钩子需要处理（[#790，任务 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.md#task-007)）。

**探索中。** 在本地浏览 Memory 和 Skill 文件，查看 memU 何时保存或更新了记忆。

## 维护：社区反馈与修复 {#maintenance}

我们优先处理你亲身遇到的问题。欢迎在 [GitHub Issues](https://github.com/NevaMind-AI/memU/issues) 里告诉我们：你当时想完成什么任务，预期是什么，实际发生了什么，对你的工作有什么影响。

欢迎使用 AI 辅助贡献。我们根据反馈提供的证据来判断问题。如果是自动探索发现的案例，请说明在实际任务中如何触发，以及会造成什么影响。

修复进展请看 [Pull Requests](https://github.com/NevaMind-AI/memU/pulls)，社区任务进度请看 [#790](https://github.com/NevaMind-AI/memU/issues/790)。
