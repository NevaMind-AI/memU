# 路线图

假设你在排查安装问题时试了三种方法，最后决定这个项目统一用 pnpm。下次开启新会话时，助手应该记得这条约定，也知道它适用于哪个项目。排障时临时试过的命令，不该变成你的长期偏好。

## Performance · 长对话里，哪些内容值得记住？ {#performance}

[Memorize](./hosts/memorize.md#tracks) 会分开处理个人偏好、项目约定等记忆和可复用的操作步骤，分别压缩两条轨道的会话记录。遇到长会话，memU 会把记录[切成多个窗口](./hosts/memorize.md#long-sessions)，自动运行时再按文本量分批提交。这样，一次漫长的排障就能分段处理。但如果最初的建议和最后的纠正落在不同窗口，最终记下来的会是哪一个？

独立项目 [Memory Bench](https://xnnehanglab.github.io/memory-bench/) 用交错的阅读、编程和音乐对话评测过 memU。[Epoch 2 的 v0.7 与 v0.7.1 对比](https://github.com/XnneHangLab/memory-bench/blob/29bde703ca3eaa4c1809beac130cdf6689c133b8/ROADMAP.md?plain=1#L41-L42) 同时改变了两件事：写入时[按主题拆分记忆](https://github.com/NevaMind-AI/memU/pull/862)，检索时去重并选出五个不同的文件。在这组配置下，关键细节保留得更多，非目标内容的干扰也增加了。单看最终回答，无法区分两项改动各自的影响。

**下一步：单独评估写入。** 我们计划用同一批长会话，固定模型和检索设置，每次只改变压缩策略或分窗策略。先检查写出的记忆：最终决定、理由和适用范围是否完整？有没有把临时尝试记成长期偏好？再比较处理耗时和 token 用量。我们会重点看那些夹杂着日志、工具输出和多次改口的对话。

## Product · 让用户看得见记忆如何工作 {#product}

**近期计划：统一检查宿主集成。** 如果你同时使用 Codex 和 Claude Code，升级 memU 后，应该能在一处看到哪些宿主已接入、哪些 Hook 缺失或需要更新。我们计划从只读检查开始，区分“已注册”和“已在当前会话触发”（[社区计划 #790](https://github.com/NevaMind-AI/memU/issues/790)，[任务 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.md#task-007)）。无法确认运行状态时，检查结果会指向对应宿主的验证步骤：[Codex](./hosts/codex.md#verify) 或 [Claude Code](./hosts/claude-code.md#verify)。

**探索：本地记忆浏览（Memory Explorer）。** 设想你可以按项目名搜索，直接查看相关 Memory 和 Skill 文件的原文，确认 pnpm 这条约定被记成了项目规则，还是全局偏好。

**探索：记忆活动（Memory Activity）。** 如果助手仍然建议用 npm，我们希望你能回看最近一次提取更新了哪些文件、本次检索命中了什么，判断是约定没写进去，还是写进去了却没被找到。

## Maintenance · 我们优先处理哪些反馈？ {#maintenance}

我们优先跟进你日常使用中亲身遇到的问题。比如：“我只在一个项目里要求用 pnpm，换到另一个项目，助手也开始用它了。” 在 [GitHub Issues](https://github.com/NevaMind-AI/memU/issues) 里告诉我们当时在做什么、期望助手记住什么、实际发生了什么，以及对你的影响。欢迎附上脱敏片段，无需先定位源码或提交修复。

欢迎用 AI 辅助排查和提交 [Pull Requests](https://github.com/NevaMind-AI/memU/pulls)。对于自动探索发现的边界情况，请说明正常使用时怎样触发、会影响什么。只要确认会造成数据丢失、隐私泄露或核心流程中断，无论问题是怎么发现的，我们都会优先处理。

想认领任务或跟进进展？请看 [#790 社区贡献计划](https://github.com/NevaMind-AI/memU/issues/790)。
