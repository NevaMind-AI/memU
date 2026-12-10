# Uninstall memU for WorkBuddy

<!-- memu-cleanup: owned-artifacts -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run once using the same `WORKBUDDY_HOME` (default `~/.workbuddy-ai` or `~/.workbuddy`)
as installation:

```sh
memu-workbuddy uninstall
```

The CLI removes memU's owned hooks from WorkBuddy's `settings.json` and cleans up
any legacy memU-owned instruction blocks from `SOUL.md` / `MEMORY.md` while
preserving unrelated hooks, user content, shared configuration, and stored
memory. Restart WorkBuddy or start a new session to unload hooks. Remove any
remaining legacy WorkBuddy automations (`{{all_task_names}}`) manually if
present.
