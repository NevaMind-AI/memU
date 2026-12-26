# 快速开始

memU 在 Agent 会话之间共享记忆和可复用技能。可以让 Agent 帮你安装，也可以自己运行命令，**选一种即可**。

**先核对版本：** 下文七个宿主的安装命令面向 0.11.0。当前[稳定版](changelog.md) 0.10.0 没有 `memu-pi`，也没有宿主顶层的 `install` / `uninstall`。使用稳定版时，请先看宿主命令的 `--help`，按 `docs install` 或 `docs uninstall` 打印的指南操作。从 Cola 或 generic 升级前，先[用旧版清理集成](../hosts/index.md#legacy-adapters)。

## 让 Agent 帮你安装

将下面这段话发给你正在使用的 Agent：

> 请阅读 [https://memu.pro/SKILL.md](https://memu.pro/SKILL.md)，使用 uv 安装或升级 memu-cli，并按照当前宿主的指南完成配置和安装。

请先授权修改宿主设置和后台处理会话历史。Agent 在 0.11.0 中按 `docs install` 打印的包内指南执行 `install --non-interactive`。缺少凭据时，请自己运行交互安装命令，**只在本机终端输入密钥，不要发到聊天中**。

## 自己运行命令

全程使用对应宿主的命令。例如稳定版的 Codex 用户完成第 1 步后，运行 `memu-codex docs install` 并按输出的指南操作，**无需执行第 2–4 步**。

## 1. 安装软件包

推荐使用 [uv](https://docs.astral.sh/uv/getting-started/installation/)，将 memU 安装到独立的工具环境：

```sh
uv tool install memu-cli
```

uv 会选择兼容的 Python 版本，并在需要时自动下载，无需自己安装和管理系统 Python。安装后若找不到命令，运行 `uv tool update-shell`，再重新打开终端。以后升级使用 `uv tool upgrade memu-cli`。

上面的命令默认安装稳定版。若要在 0.11.0 发布前试用，请改用明确选定的[预发布版](https://github.com/NevaMind-AI/memU/releases)。检查已装版本和可用命令：

```sh
uv tool list
memu-codex --help
```

## 2. 选择后端

选择记忆存在哪里。**初次使用推荐 Cloud：免费，也方便跨设备使用。**

| | ☁️ Cloud 云端 | 🗂️ Local 本地 |
| --- | --- | --- |
| 记忆存储 | memu.so 云端数据库 | 本机 SQLite，也可自建 Postgres |
| 模型服务 | 免费提供 Embedding（用于记忆检索） | 自行配置 Embedding 模型服务 |
| 使用特点 | 跨设备共享，网页查看记忆 | 自己掌控存储和模型 |
| 需要准备 | 登录 [memu.so](https://memu.so) 获取 API key | 数据库位置和模型服务配置 |

选好后继续安装，安装器会保存配置。Local 的费用、联网要求及详细设置见[配置参考](../reference/configuration.md)。

## 3. 安装宿主集成 {#_3-按宿主指南安装}

选择你使用的 Agent，运行对应命令：

| Agent | 安装命令 |
| --- | --- |
| Codex | `memu-codex install` |
| Claude Code | `memu-claude-code install` |
| pi | `memu-pi install` |
| Hermes | `memu-hermes install` |
| Cursor | `memu-cursor install` |
| OpenClaw | `memu-openclaw install` |
| WorkBuddy | `memu-workbuddy install` |

按终端提示配置共享后端，已有配置会复用。安装报错时先停下，查看诊断。

Codex 再发一条消息。Claude Code、Cursor、WorkBuddy 和 Hermes 开启新会话；按提示重启 Hermes 进程。pi 执行 `/reload` 或开启新会话。OpenClaw 执行 `openclaw gateway restart`。按[宿主指南](../hosts/index.md)核查历史调度，避免重复处理会话。

## 4. 验证连接

使用自己宿主的命令：

```sh
memu-pi doctor
memu-pi retrieve "这个项目有什么需要记住的？"
```

新存储返回空结果可能是正常情况。后端验证说明连接可用；还需要在宿主中进行一次真实对话，检查检索投递和后台记忆处理。检查失败时参阅[故障排查](../troubleshooting/index.md)。

## 卸载

运行对应宿主的卸载命令，例如 pi：

```sh
memu-pi uninstall
```

使用同一 profile 和[宿主命令](../hosts/index.md)。先看 `<binary> docs uninstall` 中的历史清理和重启步骤。`uninstall` 移除集成，保留共享配置和记忆数据。其他宿主或任务仍依赖 CLI 时请保留它。
