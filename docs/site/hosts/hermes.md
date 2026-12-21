# Hermes: retrieval and injection

## Trigger and query {#trigger}

`memu-hermes install` registers and approves two native shell hooks in the active Hermes profile: `pre_llm_call` (`memu-hermes prompt-hook`) for automatic retrieval and `on_session_end` (`memu-hermes memorize-hook`) for detached memorization, writing exact command entries into `shell-hooks-allowlist.json`. During installation, verified legacy `SOUL.md` managed blocks, `skills/memu-retrieve`, and the legacy `memu-memory` plugin are automatically cleaned up.

Start a fresh Hermes session to load the hooks (and restart running Hermes processes if a legacy plugin was removed). `HERMES_HOME` selects the profile; otherwise defaults are `%LOCALAPPDATA%\hermes` on Windows and `~/.hermes` on Linux/macOS, with `HERMES_DATA_DIR_SUFFIX` applied to platform defaults.

Queries take the current `user_message` prefix (up to 800 characters), classified as `short` or `long` around the 200-non-whitespace-character boundary. Repeated `pre_llm_call` invocations sharing the same Hermes `turn_id` within a tool-calling loop are deduplicated so retrieval runs at most once per turn.

## Injection timing and `recall_sync` {#injection}

`hosts.hermes.recall_sync` (`MEMU_HERMES_RECALL_SYNC`) controls whether `pre_llm_call` blocks the active turn:

- **`recall_sync = false` (default)**: modeled after Hindsight's async prefetch flow, the hook never blocks the active turn waiting on network or embedding calls. Turn `N` immediately consumes any cached context prefetched for the previous prompt (marked as previous-turn context; the agent ignores it if the topic changed) and spawns a detached background `prefetch` worker for Turn `N`.
- **`recall_sync = true`**: sets `[hosts.hermes] recall_sync = true` in `~/.memu/config.toml` or `MEMU_HERMES_RECALL_SYNC=true` in the environment to block synchronously up to 40 seconds and inject context for the current prompt before the LLM call runs.

In both modes, Hermes injects hook output only into the outgoing API payload copy without writing a synthetic turn into durable session history. Empty, self-session, bridging (`MEMU_BRIDGING_RUN`), or failing hook runs fail open (`{}`). The [shared result format](retrieval.md#results) applies.

## Recording is separate {#recording}

The `on_session_end` shell hook starts a detached memory worker after a completed, non-failed, non-interrupted turn. A shared workspace lock and 30-minute cooldown gate processing. Worker session IDs are excluded from later callbacks and scans; background processing depends on working headless Hermes model access. This hook records memory rather than injecting retrieval context.

When you resume an older chat and use `/branch` (or `/fork`), memU skips the copied prefix on both memory and skill tracks if it can match the messages and their original timestamps to already processed rows in the parent session. New turns and unverified history remain eligible for extraction.

## Activate and verify {#verify}

```sh
memu-hermes doctor
memu-hermes recall-settings
memu-hermes retrieve "a known saved topic"
```

Open a fresh session, send two prompts in sequence on a known saved topic (or enable `MEMU_HERMES_RECALL_SYNC=true` for single-turn sync injection), and inspect `~/.memu/hosts/hermes/log/hooks/retrieve/` (or your custom `--base-dir`). Check `status` (`prefetch_scheduled`, `prefetched_context_returned`, or `context_returned`), `recall_sync`, `counts`, and `turn_id`. Restart running Hermes processes if a legacy memU plugin was removed.

See [Configuration](../reference/configuration.md) and `memu-hermes docs install` for profile, lifecycle, and migration details.
