# WorkBuddy: retrieval and injection

## Trigger and query {#trigger}

`memu-workbuddy install` (0.11.0) verifies `codebuddy --version` (use `--agent PATH` for a custom executable) and registers `UserPromptSubmit` and `Stop` in `~/.workbuddy-ai/settings.json` or `~/.workbuddy/settings.json`. The retrieval hook uses the prompt or its prefix.

## Injection timing {#injection}

By default, `UserPromptSubmit` searches synchronously and returns matches in `additionalContext` for this turn. Disabling `recall_sync` skips this search.

## Migration and recording {#recording}

The installer cleans up managed legacy instructions in `SOUL.md` and `MEMORY.md`. `Stop` triggers [background memorization](memorize.md) using CodeBuddy. Check WorkBuddy for old memU automations to avoid duplicate processing.

## Activate and verify {#verify}

Use the desktop login or configure `CODEBUDDY_API_KEY` locally. Restart WorkBuddy or start a new session. Check backend access with `memu-workbuddy doctor` and the sync setting with `memu-workbuddy recall-settings`. Send a prompt about a known memory and verify context delivery and background processing separately. Follow `memu-workbuddy docs uninstall` for removal, then restart or open a new session.
