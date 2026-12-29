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

**Uninstall only:** Skip to [Uninstall](#uninstall). For either operation, confirm the target profile first. Codex and Claude Code use `~/.codex` and `~/.claude` respectively, even if a custom profile is active. Stop if the target differs. For other hosts, use the same `CURSOR_HOME`, `OPENCLAW_STATE_DIR`, `HERMES_HOME`, `WORKBUDDY_HOME` or `PI_CODING_AGENT_DIR` as the running host.

Never ask users to paste keys into chat, echo secrets or put plaintext credentials in command history, logs or reports. Stop on errors or conflicting instructions and report the redacted blocker.

## Install or upgrade

Confirm permission to change host settings, retrieve memory automatically and process session history in the background. For Codex, verify effective `danger-full-access`; if restricted or unknown, pause for the user to enable Full access and recheck. For Claude Code, confirm command and user-settings access. A real model request test requires separate consent.

When migrating from Cola or generic, follow `memu-cola docs uninstall` or `memu-agent docs uninstall` before upgrading. Use the approved package source and tool, preserving any version pin. Get approval before switching to a prerelease.

<!-- skill_install_command -->
```sh
pip install --upgrade memu-cli
```

Check that `<your-binary> --help` works outside a project environment.

<!-- skill_configuring_staging -->

### Configure the integration

Check `<your-binary> install --help`. If a required command or option is missing, report the version limitation. Reuse the shared backend by default:

```sh
<your-binary> install --non-interactive --json --language en
```

Use `zh` for Chinese. Honor custom `--base-dir` and executable paths (`--codex`, `--claude`, WorkBuddy `--agent`). Only Codex and Claude Code support `--install-missing`; add it if authorized to install the standalone CLI. For Claude Code, add `--test-cli` only with separate consent for a potentially billable request. Report `cli_request_verified` independently.

If backend inputs are missing, honor the user's preference. Ask once about any undecided choices (agent or manual setup, Cloud or Local).

- **Agent:** With authorization, append `--backend cloud --cloud-api-key KEY` or `--backend local --db ABSOLUTE_PATH_OR_DSN --embed-provider PROVIDER --embed-api-key KEY` (optional `--embed-model MODEL --embed-base-url URL`). Local storage alone does not make embedding offline. Respect store and model identity checks. Keys are stored in shared config and command arguments may be visible to other processes. If credentials cannot be supplied safely on the machine, use manual setup.
- **Manual:** Give the user the interactive `<your-binary> install` command for their host. Let them enter credentials locally and offer to verify the setup afterward.

Wait for the same process to exit. Require exit 0 and final `complete: true` for JSON installs. On failure, earlier changes may remain. Report backend checks and registration separately from retrieval and background recording observed in a real session. Flag pending checks and remind Codex users to restore prior permissions. Continue with the activation and migration checks below.

## Uninstall

Use the installed version. Check `<your-binary> uninstall --help`, then run `<your-binary> uninstall` once. Do not install or upgrade to remove an integration. For a known Cursor project instruction add `--path <project>/AGENTS.md`; for legacy Hermes Windows tasks pass the original `--base-dir`. If OpenClaw's `extensions/memu` or `hooks/memu` contains unknown files, stop for ownership review before removal.

Exit 0 covers this host's managed integration only. Preserve shared configuration, memory, session cursors, logs and other hosts. Keep the package while any host, worker or job needs it. Report what was removed, retained or unresolved.

## Activation and migration checks for both operations

- Start a fresh session to load or unload hooks. For pi use `/reload` or reopen pi. Restart the OpenClaw gateway (`openclaw gateway restart`) with permission. Restart running Hermes processes after legacy plugin removal. Cursor needs a signed-in IDE or `cursor-agent login`; WorkBuddy needs authenticated `codebuddy` for background work.
- Check for old OS schedules and native jobs (including Codex Desktop tasks, OpenClaw cron, Hermes cron and WorkBuddy automations). Names such as `memu-bridging-<host>`, `memu-remember-claude-code`, `memu-remember` or `memu-bridging` are clues only. Verify the host and action, save the original definition, disable authorized triggers, wait for active runs to finish, remove only confirmed jobs and verify absence. Leave ambiguous entries untouched.
- Hermes handles recognized Windows schedules automatically. For native cron use `hermes cron list --all`, `hermes cron remove <confirmed-id>`, then list again. For Claude Code uninstall on macOS run `memu-claude-code schedule status` then `memu-claude-code schedule uninstall`; on Windows run only the latter. Treat warnings as incomplete cleanup.
