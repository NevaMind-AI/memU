# Install memU for WorkBuddy

<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run the installer using the existing shared backend:

```sh
memu-workbuddy install --non-interactive --language en
```

For a new backend, pass the user's configuration using `--backend cloud
--cloud-api-key <key>` or `--backend local --db <absolute-path>` with embedding
settings. See `memu-workbuddy install --help`. Use `--language zh` if requested.

The CLI verifies `codebuddy` (`--version`, or `--agent PATH`, sharing
WorkBuddy's desktop session login or `CODEBUDDY_API_KEY`), configures and
verifies the backend, registers `UserPromptSubmit` retrieval and `Stop`
background memorization hooks (`-p --output-format stream-json`) in WorkBuddy's
`settings.json` (`~/.workbuddy-ai/settings.json` or `~/.workbuddy/settings.json`),
removes any legacy managed instruction blocks, and reads the hooks back. Stop on
a nonzero exit and report its diagnostic. On success, restart WorkBuddy or start
a new session, remove any legacy WorkBuddy automations (`{{all_task_names}}`)
if present, and tell the user automatic retrieval and background memory are
configured.
