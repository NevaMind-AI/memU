---
name: install-memu
description: Install, upgrade or uninstall memU for the current agent using its host CLI.
---

# Set up memU for this host

Identify the agent running this skill, not other apps on the machine. If the host is unknown or unsupported, stop before making changes. Use its `<your-binary>` below and confirm the user has authorized the requested changes to this home or profile.

| Host | `<your-binary>` |
| --- | --- |
| Codex | `memu-codex` |
| Claude Code | `memu-claude-code` |
| Cursor | `memu-cursor` |
| OpenClaw | `memu-openclaw` |
| Hermes Agent | `memu-hermes` |
| WorkBuddy | `memu-workbuddy` |
| pi | `memu-pi` |

In the user's language, briefly name the target host and explain the next step. Confirm the target profile first. Codex and Claude Code use `~/.codex` and `~/.claude` respectively, even if a custom profile is active. Stop if the target differs. For other hosts, use the same `CURSOR_HOME`, `OPENCLAW_STATE_DIR`, `HERMES_HOME`, `WORKBUDDY_HOME` or `PI_CODING_AGENT_DIR` as the running host.

Never ask users to paste keys into chat, echo secrets or put plaintext credentials in command history, logs or reports. Stop on conflicting instructions.

**Uninstall only:** Go directly to [Uninstall](#uninstall).

## Install or upgrade

Confirm permission to change host settings, retrieve memory automatically and process session history in the background. For Codex, verify effective `danger-full-access`; if restricted or unknown, pause for the user to enable Full access and recheck. For Claude Code, confirm command and user-settings access. A real model request test requires separate consent.

Use the approved package source and tool, preserving any version pin. Get approval before switching to a prerelease. Stop on package errors and report the redacted diagnostic.

<!-- skill_install_command -->
```sh
pip install --upgrade memu-cli
```

Check that `<your-binary> --help` works outside a project environment.

<!-- skill_configuring_staging -->

### Configure the integration

Check `<your-binary> install --help`. If a required command or option is missing, stop and report the version limitation. Reuse the shared backend by default:

```sh
<your-binary> install --non-interactive --json --language en
```

Use `zh` for Chinese. Check `install --help` for host options. Only use `--install-missing` with approval. Claude Code's `--test-cli` requires separate consent for a potentially billable request.

### Choose storage

Only if blocked on backend inputs, ask once about undecided choices in the user's language:

> 🧠 **Where would you like to store your memories?**\
> ☁️ **Cloud** — managed, cross-device, key from [memu.so](https://memu.so)\
> 💻 **Local** — self-managed, needs embeddings

If undecided, offer agent setup or manual entry. With approval and safe local credentials, rerun with `--backend cloud` or `--backend local` and the inputs listed in `install --help`. Otherwise offer `<your-binary> install` in the user's terminal.

### Progress

Use the user's language and actual JSON events (`status`, `stage`, `total_stages`, `title`). Step counts here are illustrative:

> 🚀 **Installing memU for …**\
> ✅ 1/5 Check prerequisites\
> ⏳ 2/5 Configure memory

Wait for the same process. If only the final result is available, summarize once. On other failures, stop and report the redacted diagnostic. Remind Codex users to restore prior permissions.

### Result

Require exit 0 and final `complete: true` for JSON installs. Fill in verified results and the [activation step](#apply-the-change):

> ✅ **memU configured for …**\
> 🧠 Memory: …\
> 🔗 Integration: …\
> 💡 Next: …

Report live retrieval, background recording and Claude's `cli_request_verified` separately from registration. Cursor needs a signed-in IDE or `cursor-agent login`; WorkBuddy needs authenticated `codebuddy` for background work.

## Uninstall

If OpenClaw plugin or hook files have uncertain ownership, stop before removal. Run `<your-binary> uninstall` once with the installed CLI for the target host. If the command is unavailable or fails, stop and report the redacted diagnostic. Do not install or upgrade to remove an integration.

Claude Code legacy schedules require separate cleanup. On Windows, run `memu-claude-code schedule status` with the original `--base-dir` if customized. Exit 0 means absent. Exit 3 means registered. With permission, run `memu-claude-code schedule uninstall` with the same directory to remove them. On either command, stop on exit 1 or 2, report the redacted diagnostic and keep the CLI for retry.

Exit 0 covers this host's managed integration only. Preserve shared configuration, memory, session cursors, logs and other hosts. Keep the package while any host, worker or job needs it. Report what was removed, retained or unresolved.

## Apply the change

Start a fresh session to load or unload hooks. For pi use `/reload` or reopen pi. For OpenClaw, restart the gateway (`openclaw gateway restart`) with permission.
