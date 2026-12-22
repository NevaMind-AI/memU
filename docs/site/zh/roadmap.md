# 路线图

假设你在排查安装问题时试了三种方法，最后决定这个项目统一用 pnpm。下次开启新会话时，助手应该记得这条约定，也知道它适用于哪个项目。排障时临时试过的命令，不该变成你的长期偏好。

## Performance · 长对话里，哪些内容值得记住？ {#performance}

[Memorize](./hosts/memorize.md#tracks) 会分开处理个人偏好、项目约定等记忆和可复用的操作步骤，分别压缩两条轨道的会话记录。遇到长会话，memU 会把记录[切成多个窗口](./hosts/memorize.md#long-sessions)。如果处理到一半中断怎么办？自动运行时，memU 按文本量分批，[每批完成就保存结果和进度](https://github.com/NevaMind-AI/memU/pull/888)，后续批次也能看到刚写入的记忆。

但如果最初的建议和最后的纠正落在不同窗口，最终记下来的会是哪一个？

独立项目 [Memory Bench](https://xnnehanglab.github.io/memory-bench/) 用交错的阅读、编程和音乐对话评测过 memU。[Epoch 2 的 v0.7 与 v0.7.1 对比](https://github.com/XnneHangLab/memory-bench/blob/29bde703ca3eaa4c1809beac130cdf6689c133b8/ROADMAP.md?plain=1#L41-L42) 同时改变了两件事：写入时[按主题拆分记忆](https://github.com/NevaMind-AI/memU/pull/862)，检索时去重并选出五个不同的文件。在这组配置下，关键细节保留得更多，非目标内容的干扰也增加了。单看最终回答，无法区分两项改动各自的影响。

**下一步：单独评估写入。** 我们计划用同一批长会话，固定模型和检索设置，每次只改变压缩策略或分窗策略。先检查写出的记忆：最终决定、理由和适用范围是否完整？有没有把临时尝试记成长期偏好？再比较处理耗时和 token 用量。我们会重点看那些夹杂着日志、工具输出和多次改口的对话。

## Product · 让用户看得见记忆如何工作 {#product}

为什么助手还在建议用 npm？Codex 现在[每次检索都生成一份独立的 JSON 记录](https://github.com/NevaMind-AI/memU/pull/806)，你可以核对查询、命中结果和交给助手的上下文。这是社区计划 #790 的任务 001，贡献者和维护者[先确认了范围](https://github.com/NevaMind-AI/memU/issues/790#issuecomment-6786336477)，再交付改动。

**近期计划：统一检查宿主集成。** 如果你同时使用 Codex 和 Claude Code，升级 memU 后，应该能在一处看到哪些宿主已接入、哪些 Hook 缺失或需要更新。我们计划从只读检查开始，区分“已注册”和“已在当前会话触发”（[社区计划 #790](https://github.com/NevaMind-AI/memU/issues/790)，[任务 007](https://github.com/NevaMind-AI/memU/blob/main/docs/community/tasks.md#task-007)）。无法确认运行状态时，检查结果会指向对应宿主的验证步骤：[Codex](./hosts/codex.md#verify) 或 [Claude Code](./hosts/claude-code.md#verify)。

**探索：本地记忆浏览（Memory Explorer）。** 设想你可以按项目名搜索，直接查看相关 Memory 和 Skill 文件的原文，确认 pnpm 这条约定被记成了项目规则，还是全局偏好。

**探索：记忆活动（Memory Activity）。** 我们希望把最近一次提取更新的文件和本次检索命中的内容放在一起，帮你判断是约定没写进去，还是写进去了却没被找到。

## Maintenance · 我们优先处理哪些反馈？ {#maintenance}

在 pi 里，助手明明已经回答了问题，为什么又冒出一句答非所问的回复？以前，迟到的检索结果可能触发额外回复。[调整上下文注入时机后](https://github.com/NevaMind-AI/memU/pull/835)，检索本身不再触发新一轮回答。

我们优先跟进你日常使用中亲身遇到的问题。请在 [GitHub Issues](https://github.com/NevaMind-AI/memU/issues) 里说明当时的任务、预期、实际结果和影响。欢迎附上脱敏片段，无需先定位源码或提交补丁。

我们优先审阅解决实际使用问题、回应已确认的 Issue 或落实[社区计划 #790](https://github.com/NevaMind-AI/memU/issues/790) 中任务的 [PR](https://github.com/NevaMind-AI/memU/pulls)。准备投入较多时间前，建议先和维护者确认需求与范围。

欢迎用 AI 辅助排查和贡献。对于自动探索发现的问题，请说明实际使用时如何触发、会造成什么影响。请勿用自动化扫描或 AI 批量构造边界情况，再为缺乏实际使用场景的问题逐一提交 PR。一个失败的测试本身不足以说明问题对用户的影响。维护精力有限，这类 PR 可能会被直接关闭，我们不保证逐一回复。
