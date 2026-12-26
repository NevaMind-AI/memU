# Getting started

memU shares memory and reusable skills between agent sessions. Ask your agent to install it, or run the commands yourself. **Choose one approach.**

**Version check:** The seven installers below target 0.11.0. The current [stable release](changelog.md), 0.10.0, has no `memu-pi` or top-level host `install` / `uninstall`. On stable, use your binary's `--help` and follow `docs install` or `docs uninstall` instead. Before upgrading from Cola or generic, [clean up with the previous version](../hosts/index.md#legacy-adapters).

## Ask your agent to install

Send this message to the agent you use:

> Read [https://memu.pro/SKILL.md](https://memu.pro/SKILL.md), use uv to install or upgrade memu-cli, and follow the current host's guide to configure and install the integration.

Authorize changes to host settings and background processing of session history. The agent follows the packaged `docs install` guide using `install --non-interactive` on 0.11.0. If credentials are missing, run the interactive installer yourself. **Enter keys only in your terminal, never in chat.**

## Run the commands yourself

Use the binary for your host throughout. For example, on stable, run `memu-codex docs install` and follow the printed guide **instead of steps 2–4**.

## 1. Install the package

We recommend [uv](https://docs.astral.sh/uv/getting-started/installation/) to install memU in an isolated tool environment:

```sh
uv tool install memu-cli
```

uv selects a compatible Python version and automatically downloads it if needed, so you do not need to manage a system Python installation. If the installed commands are not found, run `uv tool update-shell` and reopen your terminal. To upgrade later, run `uv tool upgrade memu-cli`.

This installs the stable release. To try 0.11.0 before release, use an explicitly selected [prerelease](https://github.com/NevaMind-AI/memU/releases) instead. Check the installed version and available commands:

```sh
uv tool list
memu-codex --help
```

## 2. Choose a backend

Choose where your memories live. **For a first setup, we recommend Cloud: it is free and works across devices.**

| | ☁️ Cloud | 🗂️ Local |
| --- | --- | --- |
| Memory storage | Cloud database at memu.so | SQLite on your computer, or self-managed Postgres |
| Model service | Free embeddings for memory retrieval | Configure your own embedding service |
| Benefits | Share across devices; view memories online | Control your storage and model |
| What to prepare | Sign in at [memu.so](https://memu.so) for an API key | Database location and model service settings |

Continue with installation after choosing; the installer saves your settings. See [Configuration](../reference/configuration.md) for Local costs, network requirements, and detailed settings.

## 3. Install your host integration {#_3-follow-the-host-installation-guide}

Run the command for your agent:

| Agent | Install command |
| --- | --- |
| Codex | `memu-codex install` |
| Claude Code | `memu-claude-code install` |
| pi | `memu-pi install` |
| Hermes | `memu-hermes install` |
| Cursor | `memu-cursor install` |
| OpenClaw | `memu-openclaw install` |
| WorkBuddy | `memu-workbuddy install` |

Follow the terminal prompts. The installer reuses existing settings or configures the shared backend. Stop on errors and check the diagnostic.

Send a new message in Codex. Open a fresh session in Claude Code, Cursor, WorkBuddy or Hermes; restart Hermes processes if requested. In pi, use `/reload` or a new session. For OpenClaw, run `openclaw gateway restart`. Check the [host guide](../hosts/index.md) for old schedules that could process sessions twice.

## 4. Verify the connection

Use your host's binary:

```sh
memu-pi doctor
memu-pi retrieve "What should I remember about this project?"
```

An empty result can be normal for a new store. Backend verification confirms connectivity; a subsequent real conversation checks retrieval delivery and background memory processing inside the host. See [Troubleshooting](../troubleshooting/index.md) if these checks fail.

## Uninstall

Run your host's uninstall command. For pi:

```sh
memu-pi uninstall
```

Use the same profile and [host binary](../hosts/index.md). Read `<binary> docs uninstall` for legacy cleanup and restart instructions. `uninstall` removes the integration and preserves shared settings and memory. Keep the CLI while other hosts or jobs depend on it.
