# Install memU for Cursor

<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run the installer using the existing shared backend:

```sh
memu-cursor install --non-interactive --language en
```

For a new backend, pass the user's configuration using `--backend cloud
--cloud-api-key <key>` or `--backend local --db <absolute-path>` with embedding
settings. See `memu-cursor install --help`. Use `--language zh` if requested.

The CLI verifies `cursor-agent` (`--version`), configures and verifies the
backend, registers `beforeSubmitPrompt` retrieval, `afterAgentResponse`
reply verification, and `stop` background memorization hooks
(`--output-format stream-json`) in `~/.cursor/hooks.json`,
and reads them back (reading both `cursor-agent` transcripts and Cursor IDE
Composer `state.vscdb`). Stop on a nonzero exit and report its diagnostic. On
success, start a new Cursor session (signed in to Cursor IDE or via
`cursor-agent login`) and remove any legacy OS scheduled bridging tasks
(`{{all_task_names}}`) if present, then tell the user automatic retrieval and
background memory are configured.
