# Install memU for Cursor

<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run the automated installer to configure the shared backend and register memU's
Cursor hooks (`beforeSubmitPrompt` retrieval and `stop` background memorization)
in `~/.cursor/hooks.json`:

```sh
memu-cursor install --non-interactive
```

If backend configuration is missing, pass `--backend cloud --cloud-api-key <KEY>`
or `--backend local --db <PATH_OR_DSN> --embed-provider <PROVIDER> --embed-api-key <KEY>`.

Cursor background memorization uses the standalone `cursor-agent` CLI (`--trust --output-format stream-json -p`)
and reads both `cursor-agent` transcripts and Cursor IDE Composer chats (`state.vscdb`).
After installation, start a new Cursor session to load `~/.cursor/hooks.json`.
If you previously registered any manual OS scheduled bridging tasks (`{{all_task_names}}`),
remove them so conversations are not processed twice.
