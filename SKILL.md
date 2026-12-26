---
name: install-memu
description: Install, upgrade or uninstall memU for the current agent using its packaged host guide.
---

# Set up memU for this host

Identify the agent running this skill, not other apps on the machine. Stop before changing anything if the host is unknown or unsupported.

| Host | `<binary>` |
| --- | --- |
| Codex | `memu-codex` |
| Claude Code | `memu-claude-code` |
| Cursor | `memu-cursor` |
| OpenClaw | `memu-openclaw` |
| Hermes Agent | `memu-hermes` |
| WorkBuddy | `memu-workbuddy` |
| pi | `memu-pi` |

**Uninstall?** Skip installation and upgrades. Run `<binary> docs uninstall` with the installed version and follow it for the same home/profile. Verify removal, including historical schedules. Preserve shared settings and memory by default, and keep the executable while other hosts or jobs need it. Report what remains.

## Install or upgrade

1. Confirm authorization to change the host settings and enable automatic retrieval and background processing of session history. For Codex, verify effective `danger-full-access` before changes; if restricted or unknown, pause and ask the user to enable Full access, then recheck. For Claude Code, confirm command and user-settings access; a real model request test requires separate consent.
2. Before upgrading from Cola or generic, follow the old `memu-cola docs uninstall` or `memu-agent docs uninstall` guide. Use the user's approved package source and tool, e.g. `uv tool install --upgrade memu-cli`. Ensure the host can find the binary outside a project environment.
3. Check `<binary> --help`, then read `<binary> docs install`. These guides print instructions, not an installation. Stable 0.10.0 lacks pi and the 0.11.0 top-level installers. Follow the installed version's guide; if it cannot meet the request, stop and explain the version requirement. Do not switch to a prerelease without approval.
4. For 0.11.0, follow the guide's `install --non-interactive` command, including host-specific flags and language. Reuse the shared backend. If a choice or credentials are missing, let the user choose Cloud or Local and run `<binary> install` interactively in their own terminal. Never request keys in chat or expose them in commands, logs or reports.
5. Wait for completion. Stop on failure or a blocker and report the redacted diagnostic. Follow the guide's activation, legacy cleanup and reporting steps. Confirm ownership before removing old tasks. Distinguish registration and `doctor` from actual retrieval and background recording in a real session. Report pending checks and remind Codex users to restore prior permissions.
