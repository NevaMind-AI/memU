# Install memU for OpenClaw

<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Run the installer using the existing shared backend:

```sh
memu-openclaw install --non-interactive --language en
```

For a new backend, pass the user's configuration using `--backend cloud
--cloud-api-key <key>` or `--backend local --db <absolute-path>` with embedding
settings. See `memu-openclaw install --help`. Use `--language zh` if requested.

The CLI verifies `openclaw` (`--version`), configures and verifies the backend,
installs the memU OpenClaw plugin (`~/.openclaw/extensions/memu/` with
`before_prompt_build` retrieval and `agent_end` background memorization), clears
legacy retrieval instructions and recognized internal hooks, and reads the plugin
config back. The installer recognizes a legacy hook by the memU marker on
the first line of `handler.js` or the original three-line `HOOK.md`. It clears
`hooks.internal.entries.memu` and removes only those two files, leaving the
directory in place if it still contains other files.
Stop on a nonzero exit and report its diagnostic. On success, restart the
OpenClaw gateway (`openclaw gateway restart`), remove any legacy OpenClaw cron
job for memU (`{{all_task_names}}`), and tell the user automatic retrieval and
background memory are configured.
