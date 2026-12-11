# Install memU for Hermes Agent

<!-- memu-hermes-install: hook-v1 -->
<!-- {{task_name}} | {{former_task_names}} | {{all_task_names}} -->

Install Hermes and make `hermes` available on PATH, then run:

```sh
memu-hermes install --non-interactive --language en
```

The installer checks CLI availability, configures and checks the memory backend,
registers `on_session_end` (detached memorization) and `pre_llm_call` (automatic
retrieval) shell hooks, approves only those exact event/command pairs in
`shell-hooks-allowlist.json`, and verifies that Hermes recognizes both hooks. It
then cleans verified legacy Windows schedules, removes a legacy managed
`memu-memory` plugin when present, and removes verified owned retrieval
instructions from `SOUL.md` and `skills/memu-retrieve/`. Repeating installation
updates hook configuration in place while preserving unrelated hooks, approvals,
and user `SOUL.md` content. The integration uses Hermes CLI commands and native
shell hooks; it does not load Hermes's Python modules.

For a new backend, pass `--backend cloud --cloud-api-key <key>` or
`--backend local --db <absolute-path>` with embedding settings. See
`memu-hermes install --help`.

## Active profile

All paths use the shared `hermes_home()` resolver. Hermes-launched subprocesses
inherit the selected profile through `HERMES_HOME`, which takes precedence.
Otherwise the platform default is `%LOCALAPPDATA%\hermes` on Windows and
`~/.hermes` on Linux/macOS. Windows falls back to
`%USERPROFILE%\AppData\Local\hermes` if LOCALAPPDATA is absent.
`HERMES_DATA_DIR_SUFFIX` applies to platform defaults.

Start a fresh Hermes session to load the updated hooks. If a legacy plugin was
removed, restart running Hermes processes to unload its callbacks. Installation
reports `restart_required=true`; it does not claim live gateway activation.

## Automatic retrieval (`pre_llm_call`) and `recall_sync`

Hermes registers a `pre_llm_call` shell hook that runs `memu-hermes prompt-hook`
and injects relevant memories before the LLM call on the wire copy without
mutating stored transcripts. Within one Hermes `turn_id`, repeated tool-loop
LLM calls are deduplicated so retrieval runs at most once per turn.

By default, `hosts.hermes.recall_sync` (`MEMU_HERMES_RECALL_SYNC`) is **`false`**:

- Each turn immediately consumes any prefetched result cached by the previous
  turn without blocking waiting on network or embedding calls, then spawns a
  detached `prefetch` worker for the current prompt so it is ready on the next
  turn.
- Set `MEMU_HERMES_RECALL_SYNC=true` (or `[hosts.hermes] recall_sync = true` in
  `~/.memu/settings.toml`) to switch to synchronous per-turn injection.
- Inspect the active setting with `memu-hermes recall-settings`. Direct manual
  queries remain available via `memu-hermes retrieve "<query>"`.

## Legacy cleanup

Installation inspects `SOUL.md` and `skills/memu-retrieve` ownership before
making lifecycle changes and automatically removes verified memU-owned blocks and
skills. Edited skills, edited managed blocks, extra files, or linked paths are
preserved and block cleanup for manual inspection; `uninstall` performs the same
verification and cleanup.

On Windows, install and uninstall inspect tasks under `\memU\` using recognized
task names, expected PowerShell wrapper action, and working directory. Errors
stop the operation; removal is verified by querying Task Scheduler again.
Generated scripts, logs, and memory are kept. Use the original `--base-dir` for
a custom legacy workspace. Preview or remove these registrations directly with:

```sh
memu-hermes schedule status
memu-hermes schedule uninstall
```

A legacy `memu-memory` plugin is removed only after checking its ownership and
files, using `hermes plugins remove memu-memory`, followed by a directory absence
check. Failed or unsupported CLI removal fails installation. Unknown files and
symlinks require inspection rather than automatic deletion.

Linux/macOS schedules and Hermes native cron require separate inspection and
removal. For native jobs use `hermes cron list --all`, inspect ownership, remove
confirmed memU bridging job IDs with `hermes cron remove <job-id>`, then list again.
Unsupported schedule cleanup commands return nonzero. Stop on a nonzero installer
exit and report its diagnostic.

## Memorization

Installation registers one managed `on_session_end` shell command in the profile's
`hooks` configuration alongside `pre_llm_call`, approving only those exact
event/command pairs in `shell-hooks-allowlist.json`. Other hooks and approvals
are preserved; no global auto-accept setting is enabled. Hermes versions without
shell-hook or structured CLI support fail the relevant operation instead of
reporting success.

A completed, non-failed, non-interrupted turn starts a detached memU worker. The
callback does not wait for prepare, model processing, or commit. The shared
workspace lock and 30-minute cooldown gate actual processing. Worker sessions are
excluded using the real session ID emitted by `hermes chat` (`Session:` startup
output and stream-json result), not the originating user's ID. Registered workers
are ignored by later callbacks and scans. Missing CLI identity is an explicit
worker error. Headless model access and full processing still depend on the
configured Hermes provider.

The CLI worker clears inherited user session identity, sets `MEMU_BRIDGING_RUN=1`,
and uses `prepare`, ordered self-evolve jobs, and `commit`. Explicit `hook-run`
uses the same admission and worker identity path. See `memu-hermes docs task` for
bridging details.
