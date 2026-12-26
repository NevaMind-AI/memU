# OpenClaw: retrieval and injection

## Trigger and query {#trigger}

`memu-openclaw install` (0.11.0) verifies `openclaw --version` and installs a plugin under `~/.openclaw/extensions/memu/`. Its `before_prompt_build` handler searches using the prompt or its prefix.

## Injection timing {#injection}

By default, the plugin searches synchronously and returns matches in `prependContext` for this turn. Disabling `recall_sync` skips this search.

## Profiles and recording {#recording}

Use the same OpenClaw profile throughout. `agent_end` triggers [background memorization](memorize.md). The installer cleans up recognized legacy retrieval instructions and internal hooks. Check OpenClaw cron separately for old memU jobs.

## Activate and verify {#verify}

Run `openclaw gateway restart` after installation or removal. Check backend access with `memu-openclaw doctor` and the sync setting with `memu-openclaw recall-settings`. Send a prompt about a known memory and verify context delivery and background processing separately. See `memu-openclaw docs uninstall` for removal and cron cleanup.
