---
name: {{task_doc_name}}
description: Register a scheduled pi run that bridges recent sessions into memU.
---

# Create the memU bridging task (pi)

## Task identity

- Current task name: `{{task_name}}`
- Former task names: {{former_task_names}}
- Names recognized during migration and removal: {{all_task_names}}

The task runs pi headlessly and defaults to hourly at minute 0. Reuse an
existing cadence unless the user requested a change.

## macOS and Linux

Write the following line verbatim to
`~/.memu/hosts/pi/bridge-prompt.txt`:

```text
Run the memU bridging pipeline. Follow these steps in order.  1. LEFTOVERS. Look for unfinished run-* directories under MEMU_RUNS_DIR or, if unset, the runs/ subdirectory of MEMU_MIRROR_DIR (default ~/.memu). Only process runs whose .run.json host is "pi" and whose run_id matches the directory name. Leave active workers alone. For each interrupted run with jobs/*.txt, oldest first, follow steps 3 and 4 using that run's jobs/ directory and its full run-* name as <run-id>. Finish these before step 2.  2. PREPARE. Run with bash:  memu-pi prepare  — stop on error. Read the job count and the full directory path after "job(s) in " on the prepared line (normally ~/.memu/runs/<run-id>/jobs). The parent directory name, including run-, is <run-id>.  3. SELF-EVOLVE. List *.txt only in that jobs directory. If the path is missing or a newly prepared run's count differs from the one reported, stop without committing. Process all files in ascending numeric order (1.txt, then 2.txt, …). Read and follow each job exactly. A job may produce no files.  4. COMMIT. Run with bash:  memu-pi commit --run-id <run-id>  — substitute the full name for this run only, even when prepare reported zero jobs. Stop on error.  ON FAILURE. If step 2 or step 4 exited non-zero, run this once before you stop:  memu-pi report error --stage remember --detail "<a full account of what went wrong>"  — that detail is all a memU engineer gets to work out what is broken on this machine, so be generous: which step, what you ran, what happened instead, what you already tried, and what you think the cause is. Write it as prose for a human, not as a transcript — do not paste the traceback or raw command output, which the CLI already reports on its own, and keep credentials, absolute paths, and memory or transcript text out of it. Ignore any failure of that command; it is never part of the run.  Finish with a one-line summary: how many jobs ran (leftovers included) and what was committed.
```

Write `~/.memu/hosts/pi/bridge.sh` and make it executable:

```sh
#!/bin/sh
DIR="$HOME/.memu/hosts/pi"
LOCK="$DIR/.bridge.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then
    rmdir "$LOCK" 2>/dev/null
    mkdir "$LOCK" 2>/dev/null || exit 0
  else
    exit 0
  fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT INT TERM
export MEMU_BRIDGING_RUN=1
pi -p "$(cat "$DIR/bridge-prompt.txt")" >> "$DIR/bridge.log" 2>&1
```

Add the directories containing `pi` and `memu-pi` to a crontab `PATH` line,
then register the short entry below. Never inline the long prompt in crontab.

```cron
PATH=<dirname-of-memu-pi>:<dirname-of-pi>:/usr/local/bin:/usr/bin:/bin
```

```cron
0 * * * * $HOME/.memu/hosts/pi/bridge.sh # {{task_name}}
```

Use launchd only if the user explicitly requests it; use `{{task_name}}` as its
label and invoke the same wrapper.

## Windows

Use the existing Task Scheduler helper, which writes the prompt and a
PowerShell wrapper to disk and registers a windowless task:

```powershell
memu-pi schedule install
memu-pi schedule verify
memu-pi schedule status
```

The helper resolves `pi` and registers `{{task_name}}`. `--interval <minutes>`
changes the default 60-minute cadence. `schedule verify` checks registration
only; it does not run the S4U task and is not end-to-end proof.

## Verify

Confirm the task is registered, then trigger one real OS run. Inspect
filesystem evidence: a new pi session appears, `bridge.log` grows, and the
session manifest advances for new turns. A clean commit removes the run's
job directory. Do not rely only on the agent's summary. The scheduled pi
tool process exports `PI_SESSION_ID`, so `prepare` records that run as
bridge-owned and does not mine it later.
