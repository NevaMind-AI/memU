# Uninstall memU for Cursor

<!-- memu-cleanup: owned-artifacts -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run once using the same `CURSOR_HOME` (default `~/.cursor`) as installation:

```sh
memu-cursor uninstall
```

Pass `--path <project>/AGENTS.md` if you also installed a project-level
retrieval instruction block.

The CLI removes memU's owned hooks from `~/.cursor/hooks.json` while preserving
unrelated hooks, user content, shared configuration, and stored memory. Start a
new Cursor session to unload hooks. Remove any remaining legacy OS schedules
(`{{all_task_names}}`) manually if present.
