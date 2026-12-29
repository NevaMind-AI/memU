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

Use `zh` for Chinese. Honor custom `--base-dir` and executable paths (`--codex`, `--claude`, WorkBuddy `--agent`). Only Codex and Claude Code support `--install-missing`; add it if authorized to install the standalone CLI. For Claude Code, add `--test-cli` only with separate consent for a potentially billable request. Report `cli_request_verified` independently.

Wait for the same process to exit. As JSON events arrive, show a short status emoji and `stage/total_stages title` using the actual `status` and stage fields. If the tool only returns a final result, summarize it once.

**Only if blocked by missing backend inputs**, explain that Cloud is managed, works across devices and needs a key from [memu.so](https://memu.so), while Local uses self-managed storage and requires an embedding provider. Ask once about undecided choices: which backend to use, and whether the agent or the user should configure it.

- **Agent:** Only with authorization and securely available local credentials, rerun the same command with `--backend cloud --cloud-api-key KEY` or `--backend local --db ABSOLUTE_PATH_OR_DSN --embed-provider PROVIDER --embed-api-key KEY` (optional `--embed-model MODEL --embed-base-url URL`). Keys are stored in shared config and command arguments may be visible to other processes.
- **Manual or unsafe to pass credentials:** Give the user `<your-binary> install` to run interactively in their terminal. Offer to verify afterward.

For any other failure, stop and report the redacted diagnostic. Earlier changes may remain. Remind Codex users to restore prior permissions.

Report configuration complete only on exit 0 with final `complete: true` in JSON mode. Give the [activation step](#apply-the-change) and distinguish backend checks and registration from retrieval and background recording observed in a real session. Cursor needs a signed-in IDE or `cursor-agent login`; WorkBuddy needs authenticated `codebuddy` for background work.

## Uninstall

If OpenClaw plugin or hook files have uncertain ownership, stop before removal. Run `<your-binary> uninstall` once with the installed CLI for the target host. If the command is unavailable or fails, stop and report the redacted diagnostic. Do not install or upgrade to remove an integration.

Exit 0 covers this host's managed integration only. Preserve shared configuration, memory, session cursors, logs and other hosts. Keep the package while any host, worker or job needs it. Report what was removed, retained or unresolved.

## Apply the change

Start a fresh session to load or unload hooks. For pi use `/reload` or reopen pi. For OpenClaw, restart the gateway (`openclaw gateway restart`) with permission.
