# Uninstall memU for OpenClaw

<!-- memu-cleanup: owned-artifacts -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run once using the same `OPENCLAW_STATE_DIR` (default `~/.openclaw`) as installation:

```sh
memu-openclaw uninstall
```

Both `uninstall` and `remove-hook` disable the marked memU plugin under
`~/.openclaw/extensions/memu/` and legacy hook under `~/.openclaw/hooks/memu/`.
They remove only verified files. If a directory contains extra files or its
contents differ from the bundled plugin or known legacy files, the command
keeps that directory, reports its path and exits with a nonzero status.
This can happen after an upgrade. Inspect the retained files before removing them.
Directories without memU files and their configuration are left alone.

A successful uninstall also removes the legacy memU retrieval block and
`memu-retrieve` skill. It preserves unrelated plugins, user content, shared
configuration and stored memory.
Restart the OpenClaw gateway (`openclaw gateway restart`) to unload hooks. Remove
any remaining legacy OpenClaw cron job (`{{all_task_names}}`) manually if
present.
