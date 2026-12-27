# Uninstall memU for OpenClaw

<!-- memu-cleanup: owned-artifacts -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run once using the same `OPENCLAW_STATE_DIR` (default `~/.openclaw`) as installation:

```sh
memu-openclaw uninstall
```

This disables and deletes memU's plugin under `~/.openclaw/extensions/memu/`
(and any legacy internal hook under `~/.openclaw/hooks/memu/`), removes any
legacy memU-owned retrieval block and `memu-retrieve` skill while preserving
unrelated plugins, user content, shared configuration, and stored memory.
Restart the OpenClaw gateway (`openclaw gateway restart`) to unload hooks. Remove
any remaining legacy OpenClaw cron job (`{{all_task_names}}`) manually if
present.
