# WorkBuddy: retrieval and injection

Sign in through WorkBuddy or set `CODEBUDDY_API_KEY` for `codebuddy`. Then run:

```sh
memu-workbuddy install
```

The installer checks `codebuddy` (or the executable specified by `--agent PATH`) and the [memory backend](../reference/configuration.md). It registers and verifies two hooks in `~/.workbuddy-ai/settings.json` or `~/.workbuddy/settings.json`. Restart WorkBuddy or open a new session to load them.

## Trigger and query {#trigger}

When you submit a prompt, `UserPromptSubmit` uses its first 800 characters to search memory.

## Injection timing {#injection}

The hook returns matches in `hookSpecificOutput.additionalContext` for the current prompt. If retrieval times out or finds nothing, WorkBuddy continues without added context.

## Migration and recording {#recording}

The `Stop` hook can start [background memorization](memorize.md) through `codebuddy`. New memories become searchable after commit.

The installer removes recognized legacy memU instruction blocks. After a successful upgrade, remove any old WorkBuddy automations dedicated to memU.

## Activate and verify {#verify}

```sh
memu-workbuddy doctor
memu-workbuddy retrieve "a known saved topic"
```

These commands check the backend. To test the hooks, ask about the same topic in the new session and check whether WorkBuddy receives the saved context.
