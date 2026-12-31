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

The installer removes recognized legacy memU retrieval instructions. If it recognizes the old internal hook [by its marker](#uninstall), it clears `hooks.internal.entries.memu` in `openclaw.json` before removing the hook files. It leaves other files in place. After a successful upgrade, remove any old OpenClaw cron jobs dedicated to memU.

## Activate and verify {#verify}

```sh
memu-openclaw doctor
memu-openclaw retrieve "a known saved topic"
```

These commands check the backend. To test the plugin, ask about the same topic after the gateway restarts and check whether OpenClaw receives the saved context.

## Uninstall {#uninstall}

Run `memu-openclaw uninstall` with the same `OPENCLAW_STATE_DIR` you used for installation. Restart the gateway after success. The command also removes the legacy memU retrieval block and `memu-retrieve` skill. Shared memory and backend settings stay in place.

Both `uninstall` and `remove-hook` disable recognized plugins and hooks before deleting files. The same rules apply to older versions:

- In `extensions/memu/`, the first line of `index.js` must be the memU plugin marker and `openclaw.plugin.json` must declare `"id": "memu"`. Only these two files and `package.json` are removed.
- In `hooks/memu/`, the first line of `handler.js` must be the memU hook marker or `HOOK.md` must match the original three lines exactly. Only `handler.js` and `HOOK.md` are removed.

The commands skip unrecognized directories and symbolic links. They remove a directory only when empty. In `uninstall --json`, `removed` counts plugins and hooks, including those whose directories still contain other files. Keeping these directories is a success and `retained` lists their paths. If disabling fails, the commands leave the files in place and exit 1. The JSON result includes the reason in `error`.
