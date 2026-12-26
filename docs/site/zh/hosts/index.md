# 宿主接入

宿主适配器将桌面或编程 Agent 连接到共享记忆后端。按宿主选择命令：

| 宿主 | 命令 |
| --- | --- |
| [Codex](codex.md) | `memu-codex` |
| [Claude Code](claude-code.md) | `memu-claude-code` |
| [Cursor](cursor.md) | `memu-cursor` |
| [OpenClaw](openclaw.md) | `memu-openclaw` |
| [Hermes](hermes.md) | `memu-hermes` |
| [WorkBuddy](workbuddy.md) | `memu-workbuddy` |
| [pi](pi.md) | `memu-pi` |

想让自己常用的 Coding Agent 也用上 memU？欢迎贡献新的宿主适配器，PR is welcome！开始前可以参考[贡献指南](https://github.com/XnneHangLab-Mirror/memU/blob/main/CONTRIBUTING.md)。

<span id="legacy-adapters"></span>

## 从 Cola 或 generic 升级

Cola、generic 适配器及 `memu-cola` / `memu-agent` 命令已移除。升级前，用旧版安装打印对应的 `memu-cola docs uninstall` 或 `memu-agent docs uninstall` 指南并执行。只移除确认归属该集成的调度、检索指令和技能；保留用户编辑、共享记忆、配置及其他宿主需要的工具。包升级不会自动清理这些集成，遗留任务和指令会调用已不存在的命令。如果已经升级，请先恢复之前的包版本完成清理。

## 安装与卸载

以下命令面向 **0.11.0**。稳定版 0.10.0 没有这些顶层命令，也不支持 pi。先按[快速开始](../guide/getting-started.md)核对版本。

| 宿主 | 安装 | 卸载 |
| --- | --- | --- |
| Codex | `memu-codex install` | `memu-codex uninstall` |
| Claude Code | `memu-claude-code install` | `memu-claude-code uninstall` |
| pi | `memu-pi install` | `memu-pi uninstall` |
| Hermes | `memu-hermes install` | `memu-hermes uninstall` |
| Cursor | `memu-cursor install` | `memu-cursor uninstall` |
| OpenClaw | `memu-openclaw install` | `memu-openclaw uninstall` |
| WorkBuddy | `memu-workbuddy install` | `memu-workbuddy uninstall` |

自己操作时运行 `install`，按提示配置后端和宿主，在本机输入密钥。`uninstall` 保留共享配置和记忆。

`<binary> docs install` 和 `<binary> docs uninstall` 只打印已装版本的指南，不执行安装或卸载。Agent 按指南执行 `install --non-interactive`，缺少凭据时交给用户在本机终端输入。

## 检索入口清理保证 {#retrieval-cleanup}

Codex、Claude Code、pi 和 Hermes 在 `install`（从旧指令/SKILL 迁移到 hook/扩展）与 `uninstall` 时，都会清理各自默认位置可确认归属的检索指令与 SKILL（`skills/memu-retrieve`，以及对应的 `AGENTS.md` / `AGENTS.override.md` / `CLAUDE.md` / `SOUL.md`）。请使用与安装相同的宿主 home/profile。自定义历史路径可先用 `remove-instruction --path <file> --skills-dir <dir> --dry-run` 预览，核验后再实际执行。

SKILL 安装和刷新会在 `SKILL.md` 旁写入 `.memu-owned.json`，记录宿主与已安装文本的指纹。只要文件未被修改，包或服务端模板变化后仍可清理，无需逐版本迁移。用户编辑、额外文件、链接或无效归属记录会让清理停止并给出诊断。没有记录的老 SKILL 只有在匹配包内内容时才自动删除；其他历史副本需要核验归属。不要直接删除归属不明的目录来绕过检查。

历史定时任务仍须按 `docs uninstall` 检查。单条命令不会枚举所有 OS/原生调度器，也不会发现所有项目/profile。在宣布完整卸载前，应报告未解决的入口。记忆库、共享配置和无关集成会被保留。重开会话（pi 也可 `/reload`），以卸载已经加载的指令或扩展。

## Hook 与激活

[检索与注入](retrieval.md)对照各宿主的触发/投递方式并解释结果格式，[记忆沉淀与抽取](memorize.md)说明后台会记住或跳过哪些内容，上表各宿主链接说明具体流程。[配置](../reference/configuration.md)介绍共享 TOML、查询提取和分数阈值。

Codex 使用异步 submit hook；Claude Code 使用 `asyncRewake`；pi 使用输入扩展和 steer 消息；Hermes 使用 `pre_llm_call` shell hook（默认 `recall_sync = false` 异步下一轮预取）。这些默认链路都不在首轮回答前阻塞等待检索；查询提取默认关闭。Cursor 和 WorkBuddy 使用提示词 hook，OpenClaw 使用插件，三者默认同步检索。

宿主可能使用模型整理记忆或按需提取查询，`MemoryService` 本身仍仅调用 Embedding。写入与检索的生命周期独立，注册成功不能证明记忆处理或上下文投递已经完成。

按[激活步骤](../guide/getting-started.md#_3-按宿主指南安装)加载对应集成。分别验证本地注册和宿主实际执行。能力随宿主、系统和版本变化，已记录的平台限制见[仓库支持矩阵](https://github.com/XnneHangLab-Mirror/memU/blob/main/README.md#agent-support)。

## 手动检索

```sh
memu-pi retrieve "我们对这个仓库知道些什么？"
```

宿主输出最多五条自包含的 `hits`，以及独立的 `resources`。命中项组合匹配正文、来源信息和本地镜像路径或内联内容。面向 Agent 的结果省略数据库 ID 和 scope 元数据。

后端检查通过但 Agent 没有收到上下文时，参阅[故障排查](../troubleshooting/index.md)。
