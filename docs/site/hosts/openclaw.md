# OpenClaw: retrieval and injection

Install the native memU plugin, then restart the gateway after installation succeeds:

```sh
memu-openclaw install
openclaw gateway restart
```

The installer checks `openclaw` and the [memory backend](../reference/configuration.md), installs the plugin in `~/.openclaw/extensions/memu/` by default, and verifies its configuration. If you use `OPENCLAW_STATE_DIR`, use the same directory for installation and the gateway.

## Trigger and query {#trigger}

Before OpenClaw builds the prompt, the plugin handles `before_prompt_build` and searches memory using the first 800 characters of the prompt.

## Injection timing {#injection}

The plugin returns matches in `prependContext` for the current turn. If retrieval times out or finds nothing, OpenClaw continues without added context.

## Migration and recording {#recording}

The `agent_end` event can start [background memorization](memorize.md). New memories become searchable after commit.

The installer cleans up recognized legacy memU retrieval instructions and the old internal hook. After a successful upgrade, remove any old OpenClaw cron jobs dedicated to memU.

## Activate and verify {#verify}

```sh
memu-openclaw doctor
memu-openclaw retrieve "a known saved topic"
```

These commands check the backend. To test the plugin, ask about the same topic after the gateway restarts and check whether OpenClaw receives the saved context.
