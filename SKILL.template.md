---
name: install-memu
description: Install, upgrade or uninstall memU for the current agent using its packaged host guide.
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

**Uninstall only:** Skip the steps below. Run `<your-binary> docs uninstall` with the installed version and follow the printed guide. Verify removal, including legacy schedules. Preserve shared settings and memory by default and keep the executable while other hosts or jobs need it. Report what was removed and what remains.

## Install or upgrade

Confirm permission to change host settings, retrieve memory automatically and process session history in the background. For Codex, verify effective `danger-full-access`; if restricted or unknown, pause for the user to enable Full access and recheck. For Claude Code, confirm command and user-settings access. A real model request test requires separate consent.

Only the user enters credentials, locally in their terminal. Never request keys in chat or include them in commands, logs or reports. Stop on errors or conflicting instructions and report the redacted blocker.

When migrating from Cola or generic, follow `memu-cola docs uninstall` or `memu-agent docs uninstall` before upgrading. Use the approved package source and tool, preserving any version pin. Get approval before switching to a prerelease.

```sh
{{skill_install_command}}
```

Check that `<your-binary> --help` works outside a project environment. If custom endpoints are required, configure them before initialization or reading the install guide. Check `<your-binary> config --help` for support, use the CLI only and verify both endpoints with `<your-binary> config show`. If this cannot be done first, stop.{{skill_configuring_staging}}

## Follow the installed version's guide

Run `<your-binary> docs install` and read the full output. This prints instructions; it does not install the integration. Reuse the existing shared backend. Run `<your-binary> init` only if the guide requires it. If a required command is missing, report the version limitation.

When supported, follow the guide's `<your-binary> install --non-interactive` command with its host-specific flags and language. If a backend choice or credentials are missing, have the user run the interactive `<your-binary> install` locally to choose Cloud or Local and enter credentials.

Wait for completion. Follow the guide's activation, cleanup, verification and reporting steps. Confirm ownership before removing old tasks. Report registration and `doctor` separately from retrieval and background recording observed in a real session. Flag pending checks and remind Codex users to restore prior permissions.
