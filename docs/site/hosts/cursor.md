# Cursor: retrieval and injection

Install `cursor-agent` and sign in through Cursor IDE or `cursor-agent login`. Then run:

```sh
memu-cursor install
```

The installer checks `cursor-agent` and the [memory backend](../reference/configuration.md), then registers and verifies two hooks in `~/.cursor/hooks.json`. Start a new Cursor session to load them.

## Trigger and query {#trigger}

When you submit a prompt, `beforeSubmitPrompt` uses its first 800 characters to search memory.

## Injection timing {#injection}

The hook returns matches in `additional_context` for the current prompt. If retrieval times out or finds nothing, Cursor continues without added context.

## Background memory {#recording}

The `stop` hook can start [background memorization](memorize.md) through `cursor-agent`. memU reads both CLI transcripts and Cursor IDE Composer history. New memories become searchable after commit.

If upgrading, remove any legacy memU scheduled tasks for Cursor after installation succeeds.

## Activate and verify {#verify}

```sh
memu-cursor doctor
memu-cursor retrieve "a known saved topic"
```

These commands check the backend. To test the hooks, ask about the same topic in the new session and check whether Cursor receives the saved context.
