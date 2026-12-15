# Uninstall memU for OpenClaw

<!-- memu-cleanup: owned-artifacts -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run once using the same `OPENCLAW_STATE_DIR` (default `~/.openclaw`) as installation:

```sh
memu-openclaw uninstall
```

Both `uninstall` and `remove-hook` disable and remove recognized memU hooks,
including those installed by older versions.

- In `~/.openclaw/extensions/memu/`, the first line of `index.js` must be
  the memU plugin marker and `openclaw.plugin.json` must declare `"id": "memu"`.
  The commands remove only these two files and `package.json`.
- In `~/.openclaw/hooks/memu/`, either the first line of `handler.js` must be
  the memU hook marker or `HOOK.md` must match the original three lines.
  The commands remove only `handler.js` and `HOOK.md`.

The commands skip symbolic links and remove only empty directories. They
report any directories kept because other files remain. This still counts
as success. `uninstall --json` lists these paths in `retained`. If the
configuration cannot be disabled, the command exits with status 1 and
reports the reason in `error` with `--json`.

A successful uninstall also removes the legacy memU retrieval block and
`memu-retrieve` skill. It preserves unrelated plugins, user content, shared
configuration and stored memory.
Restart the OpenClaw gateway (`openclaw gateway restart`) to unload hooks. Remove
any remaining legacy OpenClaw cron job (`{{all_task_names}}`) manually if
present.
