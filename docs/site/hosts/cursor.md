# Cursor: retrieval and injection

## Trigger and query {#trigger}

With `cursor-agent` on PATH, run `memu-cursor install` (0.11.0). It verifies `cursor-agent --version` and registers `beforeSubmitPrompt` and `stop` in `~/.cursor/hooks.json`. The retrieval hook uses the prompt or its prefix.

## Injection timing {#injection}

By default, `beforeSubmitPrompt` searches synchronously and returns matches in `additional_context` for this turn. Disabling `recall_sync` skips this search.

## Recording is separate {#recording}

`stop` triggers [background memorization](memorize.md) from CLI transcripts and IDE Composer history. Check for old OS schedules to avoid duplicate processing.

## Activate and verify {#verify}

Sign in through Cursor IDE or `cursor-agent login`, then open a new session. Run `memu-cursor doctor` for backend access and `memu-cursor recall-settings` for the sync setting. Send a prompt about a known memory and check context delivery and background processing separately.

For removal, follow `memu-cursor docs uninstall` with the same `CURSOR_HOME`. To also clean up an old project instruction, use `memu-cursor uninstall --path <project>/AGENTS.md`. Open a new session to unload the hooks.
