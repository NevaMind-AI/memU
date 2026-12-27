"""Installer-owned messages; child commands retain their original diagnostics."""

# Chinese source messages use Chinese punctuation.
# ruff: noqa: RUF001

from contextvars import ContextVar

LANGUAGE: ContextVar[str] = ContextVar("host_install_language", default="en")

_EN = {
    "pi 扩展安装位置已有非 memU 文件或链接，请检查归属后重试。": "The pi extension location contains an unowned file or symlink; check ownership before retrying.",
    "配置并检查 pi 扩展": "Configuring and checking the pi extension",
    "\n👋  欢迎安装 memU · pi": "\n👋  Welcome to memU · pi",
    "   pi：{path}": "   pi: {path}",
    "未在 PATH 中找到 pi；请在可运行 pi 的终端中重新安装 memU。": "pi was not found on PATH; rerun memU installation in a terminal where pi is available.",
    "另一个 pi 扩展安装正在运行，请稍后重试。": "Another pi extension installation is running; retry later.",
    "配置并检查 Hermes hooks": "Configuring and checking Hermes hooks",
    "pi 扩展回读验证失败，请重新运行安装。": "pi extension readback verification failed; rerun installation.",
    "在 pi 中运行 /reload 或重新打开会话，启用自动检索和后台记忆。": "Run /reload in pi or open a new session to enable automatic retrieval and background memory.",
    "配置并检查 Cursor hooks": "Configuring and checking Cursor hooks",
    "\n👋  欢迎安装 memU · Cursor": "\n👋  Welcome to memU · Cursor",
    "   Cursor CLI：{path}": "   Cursor CLI: {path}",
    "未在 PATH 中找到 cursor-agent；请先安装 Cursor Agent CLI 并在可运行的终端中重新安装 memU。\n{hint}": (
        "cursor-agent was not found on PATH; install the Cursor Agent CLI and rerun memU installation.\n{hint}"
    ),
    "Cursor CLI 启动检查失败，cursor-agent --version 未通过；请检查程序是否完整。": (
        "Cursor CLI check failed (cursor-agent --version); check that the executable is intact."
    ),
    "Cursor hooks 配置无效或为符号链接，请先检查归属后重试。": (
        "Cursor hooks.json is invalid or a symlink; inspect ownership before retrying."
    ),
    "另一个 Cursor hook 安装正在运行，请稍后重试。": "Another Cursor hook installation is running; retry later.",
    "Cursor hooks 回读验证失败，请重新运行安装。": "Cursor hooks readback verification failed; rerun installation.",
    "请新开 Cursor 会话以加载 memU hooks。后台记忆需保持 Cursor IDE 已登录或运行过 `cursor-agent login`。": (
        "Start a new Cursor session to load memU hooks. Background memorization requires a signed-in Cursor IDE session or `cursor-agent login`."
    ),
    "配置并检查 OpenClaw 插件": "Configuring and checking the OpenClaw plugin",
    "\n👋  欢迎安装 memU · OpenClaw": "\n👋  Welcome to memU · OpenClaw",
    "   OpenClaw CLI：{path}": "   OpenClaw CLI: {path}",
    "未在 PATH 中找到 openclaw；请在可运行 openclaw 的终端中重新安装 memU。": (
        "openclaw was not found on PATH; rerun memU installation in a terminal where openclaw is available."
    ),
    "OpenClaw CLI 启动检查失败，openclaw --version 未通过；请检查程序是否完整。": (
        "OpenClaw CLI check failed (openclaw --version); check that the executable is intact."
    ),
    "OpenClaw 插件安装位置已有非 memU 文件或链接，请检查归属后重试。": (
        "The OpenClaw plugin location contains an unowned file or symlink; check ownership before retrying."
    ),
    "openclaw.json 配置无效、为符号链接或显式禁用了 memu，请检查后重试。": (
        "openclaw.json is invalid, a symlink, or explicitly denies memu in plugins.deny; inspect it before retrying."
    ),
    "另一个 OpenClaw 插件安装正在运行，请稍后重试。": "Another OpenClaw plugin installation is running; retry later.",
    "OpenClaw 插件回读验证失败，请重新运行安装。": "OpenClaw plugin readback verification failed; rerun installation.",
    "请重启 OpenClaw 网关（`openclaw gateway restart`）或新开会话以加载 memU 插件。": (
        "Restart the OpenClaw gateway (`openclaw gateway restart`) or open a new session to load the memU plugin."
    ),
    "配置并检查 WorkBuddy hooks": "Configuring and checking WorkBuddy hooks",
    "\n👋  欢迎安装 memU · WorkBuddy": "\n👋  Welcome to memU · WorkBuddy",
    "   CodeBuddy CLI：{path}": "   CodeBuddy CLI: {path}",
    "未在 PATH 中找到 codebuddy；请先安装 CodeBuddy CLI 并在可运行的终端中重新安装，或使用 --agent PATH 指定程序。\n{hint}": (
        "codebuddy was not found on PATH; install the CodeBuddy CLI and rerun installation, or supply --agent PATH.\n{hint}"
    ),
    "CodeBuddy CLI 启动检查失败，codebuddy --version 未通过；请检查程序是否完整。": (
        "CodeBuddy CLI check failed (codebuddy --version); check that the executable is intact."
    ),
    "WorkBuddy settings.json 格式无效或为符号链接，请先检查归属后重试。": (
        "WorkBuddy settings.json is invalid or a symlink; inspect ownership before retrying."
    ),
    "另一个 WorkBuddy hook 安装正在运行，请稍后重试。": "Another WorkBuddy hook installation is running; retry later.",
    "WorkBuddy hooks 回读验证失败，请重新运行安装。": "WorkBuddy hooks readback verification failed; rerun installation.",
    "请重启 WorkBuddy 或新开会话以加载 memU hooks。如曾配置 WorkBuddy 定时任务，请自行删除。": (
        "Restart WorkBuddy or start a new session to load memU hooks. Remove any previously created WorkBuddy automations yourself."
    ),
    "   请在 cc-switch 等工具中完成配置，按回车重新检查：": "   Configure in cc-switch or another tool, then press Enter to recheck: ",
    "   ← {reply} · {seconds} 秒": "   ← {reply} · {seconds}s",
    "Claude 请求失败（退出码 {code}，{seconds} 秒）。": "Claude request failed (exit {code}, {seconds}s).",
    "   PATH：已配置，新终端生效。": "   PATH: configured; available in new terminals.",
    "   → Reply OK. · 等待回复（最多 60 秒）": "   → Reply OK. · Waiting for response (up to 60s)",
    "Claude 未返回有效 JSON 回复。": "Claude did not return valid JSON.",
    "没有收到有效回复。": "No valid response was received.",
    "   Claude CLI：{path}": "   Claude CLI: {path}",
    "Claude 请求等待超过 60 秒；请检查服务连接后重试。": "Claude request timed out after 60 seconds; check provider connectivity and retry.",
    "   验证调用？少量费用 · 不保存本地会话 [Y/n] ": "   Test request? Small charge · no local session history [Y/n] ",
    "请选择 y 或 n。": "Choose y or n.",
    "调用验证失败。": "Request verification failed.",
    "   调用：已跳过，服务可用性未验证。": "   Request: skipped; provider access unverified.",
    "   认证：已配置，待请求验证。": "   Authentication: configured; request unverified.",
    "\n   🔐  配置认证\n   1. Claude 账号登录\n   2. 输入 API key / token\n   3. cc-switch 等外部工具\n   4. 稍后配置": "\n   🔐  Configure authentication\n   1. Claude account login\n   2. Enter API key / token\n   3. cc-switch or other external tools\n   4. Configure later",
    "   请选择 [1/2/3/4]：": "   Choose [1/2/3/4]: ",
    "   API 地址：": "   API endpoint: ",
    "   凭据类型 [api-key/token]（默认 api-key）：": "   Credential type [api-key/token] (api-key): ",
    "   凭据（明文保存到 ~/.claude/settings.json）：": "   Credential (saved in plaintext in ~/.claude/settings.json): ",
    "认证已暂缓；后台记忆尚不可用。稍后运行 `memu-claude-code auth`，再重新安装。": "Authentication deferred; background memory is not ready. Run `memu-claude-code auth` later, then rerun install.",
    "Claude 登录未完成；请重新运行 `memu-claude-code auth`。": "Claude login did not complete; rerun `memu-claude-code auth`.",
    "请选择 login、provider、external 或 later。": "Choose login, provider, external or later.",
    "准备 Claude CLI": "Preparing Claude CLI",
    "\n👋  欢迎安装 memU · Claude Code": "\n👋  Welcome to memU · Claude Code",
    "重新打开 Claude 会话使 hook 配置生效。如曾配置 memU 定时任务，请自行暂停或移除。": "Open a new Claude session to load hooks. Pause or remove any previously configured memU schedules yourself.",
    "📥  正在下载官方 {host} 安装器：{url}": "📥  Downloading the official {host} installer: {url}",
    "安装已取消": "Installation cancelled",
    "输入已结束，安装已停止。请在交互终端重新运行，或使用 --non-interactive 并提供所需参数。": "Input ended; installation stopped. Run in an interactive terminal, or use --non-interactive with the required options.",
    "   独立 Codex CLI：{path}": "   Standalone Codex CLI: {path}",
    "\n👋 欢迎安装 memU\n   为 Codex 配置自动检索和后台记忆。": "\n👋 Welcome to memU\n   Set up automatic retrieval and background memory for Codex.",
    "已完成": "Done",
    "安装暂时无法继续": "Installation needs your attention",
    "安装未完成": "Installation failed",
    "\n🎉 memU 安装完成！自动检索和后台记忆已就绪。": "\n🎉 memU is ready! Automatic retrieval and background memory are configured.",
    "   {mode} 后端连接正常": "   {mode} backend connection verified",
    "📦 正在运行官方安装器，下载和安装可能需要几分钟……": "📦 Running the official installer; download and setup may take a few minutes…",
    "官方安装器下载失败：HTTP {code}。服务器拒绝了下载请求。": "Official installer download failed: HTTP {code}. The server refused the download request.",
    "无法连接官方安装器下载服务，请检查网络和代理设置。": "Cannot connect to the official installer download service. Check your network and proxy settings.",
    "Codex 命令等待超过 {seconds} 秒，已停止。": "The Codex command timed out after {seconds} seconds.",
    "官方安装器退出，错误码 {code}。请查看上方安装器输出。": "The official installer exited with code {code}. See its output above.",
    "可以在网络恢复后重新运行，或自行安装 Codex 后使用 --codex PATH 指定程序。": "Retry once connectivity is restored, or install Codex yourself and select it with --codex PATH.",
    "未找到 Codex CLI。添加 --install-missing 可使用官方安装器补装。": "Codex CLI was not found. Add --install-missing to use the official installer.",
    "官方安装器已退出，但仍未找到 Codex CLI。请检查安装器输出或使用 --codex PATH 指定程序。": "The official installer finished but Codex CLI was not found. Check its output or select the executable with --codex PATH.",
    "Codex CLI 启动检查失败，codex --version 未返回有效版本。请检查程序是否完整。": "Codex --version did not return a valid version. Check that the executable is intact.",
    "指定的 Codex 程序不存在，请检查 --codex 路径。": "The selected Codex executable does not exist. Check the --codex path.",
    "检查安装条件": "Checking installation conditions",
    "准备 memU 与记忆后端": "Preparing memU and the memory backend",
    "准备 Codex CLI": "Preparing Codex CLI",
    "配置自动记忆与检索": "Configuring automatic memory and retrieval",
    "完成安装检查": "Completing installation checks",
    "后端尚未配置；使用 --backend cloud 或 --backend local 提供配置。": "The backend is not configured; supply --backend cloud or --backend local and its settings.",
    "记忆后端 [cloud/local]：": "Memory backend [cloud/local]: ",
    "请选择 cloud 或 local。": "Choose cloud or local.",
    "提供后端配置时需明确 --backend cloud 或 local。": "Specify --backend cloud or local when supplying backend settings.",
    "后端配置未通过保护检查；已有配置保留，请检查 config 诊断。": "Backend configuration was refused; existing settings are preserved. Check the config diagnostics.",
    "后端 doctor 未通过，请修复连接或配置后重跑。": "Backend doctor failed; repair connectivity or configuration and retry.",
    "Cloud 后端需要 --cloud-api-key 或已有配置。": "The Cloud backend needs --cloud-api-key or an existing configured key.",
    "memU Cloud API key：": "memU Cloud API key: ",
    "本地数据库路径 [~/.memu/memu.sqlite3]：": "Local database path [~/.memu/memu.sqlite3]: ",
    "Embedding provider [openai]：": "Embedding provider [openai]: ",
    "Embedding model [provider 默认]：": "Embedding model [provider default]: ",
    "Embedding endpoint [provider 默认]：": "Embedding endpoint [provider default]: ",
    "Embedding API key（本地服务可使用占位值）：": "Embedding API key (local services may use a placeholder): ",
    "本地后端需要 --db 指定持久化存储。": "The local backend needs --db to specify persistent storage.",
    "hook 配置为符号链接，请先检查其归属和目标。": "The hook configuration is a symlink; check its ownership and target first.",
    "~/.codex/hooks.json 格式无效；请先修复，安装器不会覆盖。": "~/.codex/hooks.json is invalid; repair it first. The installer will preserve it.",
    "旧检索指令清理失败。": "Legacy retrieval cleanup failed.",
    "旧检索 skill 含额外文件或链接，请由 Agent 确认归属后定向清理。": "The legacy retrieval skill contains extra files or links; ask an Agent to verify ownership and clean it up selectively.",
    "旧检索 skill 与内置版本不同，请由 Agent 检查编辑和归属后定向清理。": "The legacy retrieval skill differs from the packaged version; ask an Agent to inspect edits and ownership before selective cleanup.",
    "全局指令为链接，请先检查归属和目标。": "The global instruction file is a link; check its ownership and target first.",
    "旧检索 managed block 含未知编辑，请由 Agent 检查后定向清理。": "The legacy retrieval managed block has unknown edits; ask an Agent to inspect it before selective cleanup.",
    "如果你使用 Codex Desktop，且以前自行安装过 memU 定时任务，现在可以自行暂停或移除它们，避免重复处理记忆。": "If you use Codex Desktop and previously set up memU scheduled tasks yourself, you can now pause or remove them to avoid processing memory twice.",
    "是否使用官方安装器补装 Codex？[y/N] ": "Install missing Codex using the official installer? [y/N] ",
    "另一个安装进程正在运行，请稍后重新发起安装。": "Another installer is running; start installation again later.",
    "请检查本地诊断并重新运行安装。": "Check the local diagnostics and run the installer again.",
}


def text(message: str, **values: str) -> str:
    """Translate installer messages without altering protocol status values."""
    translated = _EN.get(message, message) if LANGUAGE.get() == "en" else message
    return translated.format(**values) if values else translated
