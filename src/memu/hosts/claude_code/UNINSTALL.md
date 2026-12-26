# Uninstall memU for Claude Code

<!-- memu-cleanup: owned-artifacts -->
<!-- memu-claude-install: cli-v1 -->

Run once and report the CLI result in the user's language:

```sh
memu-claude-code uninstall --language en
```

Use `--language zh` for Chinese. The command removes memU hooks and owned
retrieval instructions/skills at the default paths, preserving user content,
other integrations, shared configuration and memory. It works without Claude CLI.

Exit 0 completes this command's cleanup. On a nonzero exit, stop and report the
diagnostic. File checks and deletion belong to the CLI. Open a fresh Claude
session to load the settings change.

Before removing the executable, clean up legacy schedules separately. On
Windows and macOS, the CLI checks ownership and verifies removals.

## Windows

Start with `memu-claude-code schedule status`. This check is read-only.
The JSON `registrations` list shows the state, account, action and working directory.

Pass the original `--base-dir <directory>` to both commands if the
installation used a custom directory. The default is `~/.memu/hosts/claude-code`.
Both commands print one JSON object.

- Exit 0 means `absent`. No further schedule cleanup is needed.
- If `schedule status` exits with code 3 (`registered`), run `memu-claude-code schedule uninstall`.
  It checks both names and verifies that neither remains before deleting
  `memu-bridge.ps1`, `bridge-prompt.txt` and `.schedule.claude-code.json`.
  It keeps `bridge.log`. Exit 0 means `absent`, including on a repeat run.
- If either command exits with code 1 or 2, stop and report `reason` and `errors`.
  Exit 2 means `inspect_failed`. Exit 1 means `unrecognized_action`, `running`
  or `remove_failed`. The CLI keeps the files needed for retry if it cannot
  confirm task removal. For `running`, future triggers
  are disabled. Wait for the current run to finish and retry. Tasks running
  under another account or SYSTEM are left in place.

## macOS

Run these commands in order. Stop if either exits nonzero.
On macOS, `schedule status` exits with code 0 for both `absent` and `registered`.

```sh
memu-claude-code schedule status
memu-claude-code schedule uninstall
```

## Incomplete cleanup

If cleanup fails or remains incomplete, retain the executable, report the
diagnostic and stop. Do not inspect or delete scheduler files manually.
Troubleshooting requires a separate request. On other platforms, report that
schedule cleanup is unsupported and retain the executable if known registrations
still need it.

Legacy task names: current `{{task_name}}`; former {{former_task_names}};
all recognized names: {{all_task_names}}.
