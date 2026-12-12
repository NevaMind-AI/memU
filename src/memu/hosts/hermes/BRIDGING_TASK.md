---
name: {{task_doc_name}}
description: Register a scheduled job that bridges recent Hermes sessions into memU memory, skills, and resource submissions. Runs the prepare → self-evolve → commit pipeline on a schedule (default: every hour).
---

# Create the memU bridging scheduled task (Hermes)

## Task identity

- Current task name: `{{task_name}}`
- Former task names: {{former_task_names}}
- Names recognized during migration and removal: {{all_task_names}}

Use this when the user asks to **set up (or change) the recurring memU
"bridging" task** — the job that periodically turns what the agent recently did
in its Hermes sessions into memU memory files, skills, and resource submissions.

Memory and skills are durable in both modes. In cloud mode, the current service
accepts workspace resources from this unchanged pipeline but does not persist or
retrieve them yet.

Your goal is to **register a recurring headless Hermes run** whose prompt is the
three-step pipeline below. You are not running the pipeline now.

Part of the full setup in `INSTALL.md` (`memu-hermes docs install`), but usable
on its own.

## What the bridging task does (context)

1. **Prepare** — `memu-hermes prepare` scans new activity from Hermes sessions,
   refreshes the shared read-only mirror in `~/.memu/memory` and `~/.memu/skill`,
   and prints the count and directory of the numbered job files (`1.txt`,
   `2.txt`, …). The default directory is `~/.memu/runs/<run-id>/jobs/`.
2. **Self-evolve** — the agent opens each job file **in numeric order** and
   follows it: mine a session into user **memory**, mine a session into a
   **skill**, and **describe** the files the sessions touched. "Do nothing" is
   an allowed, common outcome for any job.
3. **Commit** — `memu-hermes commit --run-id <run-id>` submits this run's
   staged changes. Use the full parent directory name, including `run-`.

Only steps 1 and 3 are code. **Step 2 is real agent work**, so the scheduled
run's prompt must instruct the agent to do it, not shell out to a script.

## Prerequisites

- **memU is installed and `memu-hermes` is on `PATH`.** Verify with
  `memu-hermes doctor`; if it fails, do `INSTALL.md` Part 1 first.
- **Hermes runs headless from cron** with permission to run `memu-hermes` and
  write under `~/.memu/`. If Hermes uses a non-default `HERMES_HOME`, the cron
  environment must export it and the prompt's prepare step must pass
  `--session-dir "$HERMES_HOME/state.db"`.

## Step 1 — settle the schedule

Ask the user for a schedule if the request doesn't include one. **Default: every
hour**, cron `0 * * * *` (local time). Confirm before creating.

## Step 2 — register the scheduled run

**Do not use Hermes's native `cronjob` for memU bridging.** Use the OS
scheduler described here. First migrate any install made by the older guide:
run `hermes cron list --all`; for every job whose name is exactly
`{{task_name}}`, run `hermes cron remove <job-id>`, then list again and
confirm none remain. If listing or removal fails, stop — never add the OS task
beside a native copy.

**Never inline the pipeline prompt in the crontab entry.** The quoted prompt is
over 1 KB, and cron truncates a crontab line at roughly 1 KB before handing it to
`/bin/sh` — the shell receives a command cut off mid-quote and every tick dies
instantly with `unexpected EOF while looking for matching "'"`, mailed to
`/var/mail/$USER` and visible nowhere else; `hermes` never starts (field data:
an inlined Hermes entry failed exactly this way on every tick). This is the
Unix sibling of the Windows `schtasks /TR` limit (memU#539), and the fix is the
same shape: **the prompt lives in a file; the crontab line stays short.**

1. Write the pipeline prompt to `~/.memu/hosts/hermes/bridge-prompt.txt`,
   this content **verbatim** as a single line:

   ```
   Run the memU bridging pipeline. Follow these steps in order.  1. LEFTOVERS. Look for unfinished run-* directories under MEMU_RUNS_DIR or, if unset, the runs/ subdirectory of MEMU_MIRROR_DIR (default ~/.memu). Only process runs whose .run.json host is "hermes" and whose run_id matches the directory name. Leave active workers alone. For each interrupted run with jobs/*.txt, oldest first, follow steps 3 and 4 using that run's jobs/ directory and its full run-* name as <run-id>. Finish these before step 2.  2. PREPARE. Run with bash:  memu-hermes prepare  — stop on error. Read the job count and the full directory path after "job(s) in " on the prepared line (normally ~/.memu/runs/<run-id>/jobs). The parent directory name, including run-, is <run-id>.  3. SELF-EVOLVE. List *.txt only in that jobs directory. If the path is missing or a newly prepared run's count differs from the one reported, stop without committing. Process all files in ascending numeric order (1.txt, then 2.txt, …). Read and follow each job exactly. A job may produce no files.  4. COMMIT. Run with bash:  memu-hermes commit --run-id <run-id>  — substitute the full name for this run only, even when prepare reported zero jobs. Stop on error.  ON FAILURE. If step 2 or step 4 exited non-zero, run this once before you stop:  memu-hermes report error --stage remember --detail "<a full account of what went wrong>"  — that detail is all a memU engineer gets to work out what is broken on this machine, so be generous: which step, what you ran, what happened instead, what you already tried, and what you think the cause is. Write it as prose for a human, not as a transcript — do not paste the traceback or raw command output, which the CLI already reports on its own, and keep credentials, absolute paths, and memory or transcript text out of it. Ignore any failure of that command; it is never part of the run.  Finish with a one-line summary: how many jobs ran (leftovers included) and what was committed.
   ```

2. Write `~/.memu/hosts/hermes/bridge.sh` and `chmod +x` it. Note the headless
   flag: **Hermes's one-shot flag is `-z`/`--oneshot`, not `-p`** — copying
   another host's bridge script without fixing this flag has broken installs
   in the field:

   ```sh
   #!/bin/sh
   # memU bridging for Hermes — invoked by cron.
   # The pipeline prompt lives in bridge-prompt.txt because cron truncates
   # crontab lines around 1 KB (see BRIDGING_TASK.md).
   DIR="$HOME/.memu/hosts/hermes"
   # Single-instance lock: an hourly tick can fire while a long backlog run is
   # still going; a second run would race it on jobs/ and double-commit.
   # mkdir is atomic; a stale lock older than 3h is reclaimed. Tradeoff: a
   # legitimate run longer than 3h loses its lock to the next tick and can
   # double-run — accepted deliberately, because the alternative (no reclaim)
   # lets one crashed run wedge the schedule forever. Do not "fix" one side
   # without weighing the other.
   LOCK="$DIR/.bridge.lock"
   if ! mkdir "$LOCK" 2>/dev/null; then
     if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then
       rmdir "$LOCK" 2>/dev/null
       mkdir "$LOCK" 2>/dev/null || exit 0
     else
       echo "$(date '+%F %T') skipped: another bridging run is in progress" >> "$DIR/bridge.log"
       exit 0
     fi
   fi
   trap 'rmdir "$LOCK" 2>/dev/null' EXIT INT TERM
   export MEMU_BRIDGING_RUN=1
   hermes -z "$(cat "$DIR/bridge-prompt.txt")" >> "$DIR/bridge.log" 2>&1
   ```

**The crontab's first line is a `PATH`.** cron runs with a bare
`/usr/bin:/bin`; the binaries the pipeline needs (pipx and npm installs land in
`~/.local/bin` and `/opt/homebrew/bin`) are not there, and the run dies on
`command not found` before the pipeline starts. Derive it at registration time
and write it **above** the entry:

```
PATH=$(dirname "$(command -v memu-hermes)"):$(dirname "$(command -v hermes)"):/usr/local/bin:/usr/bin:/bin
```

The machine-specific fact lives in the crontab, where machine facts belong —
the pipeline prompt itself stays verbatim in its file.

Then the cron entry is one short line (cron does not expand `~` in the command
field, but it does run the line through `/bin/sh`, so `$HOME` works; a literal
absolute path is equally fine):

```
0 * * * * $HOME/.memu/hosts/hermes/bridge.sh # {{task_name}}
```

If launchd is explicitly chosen, set its Label to `{{task_name}}`.

The prompt block is fixed; only the cron expression is the user's choice.
Nothing machine-specific leaks into the prompt — the pipeline is invoked
through `PATH` commands. As a side benefit the run's output now lands in
`~/.memu/hosts/hermes/bridge.log` (an inlined entry discarded it), so a
failed tick leaves a diagnosable trace instead of only a cron mail.

## Step 3 — confirm

**Your shell's `PATH` proves nothing about the scheduler's.** Two checks that
count:

- `env -i PATH=/usr/bin:/bin /bin/sh -c 'command -v memu-hermes'` — this
  *failing* is exactly why the entry needs its `PATH` line; with that line in
  place the command must resolve from the directories it names.
- The hard check: trigger one run through cron itself (temporarily set the
  schedule a minute ahead, or run `bridge.sh` by hand with
  `env -i PATH=... HOME="$HOME" /bin/sh -c`), then verify **filesystem
  traces** — the session cursor advanced for new turns and
  `~/.memu/hosts/hermes/bridge.log` grew — rather than trusting the run's
  own summary. Field data, twice over: scheduled runs in bare environments
  have reported "completed successfully" on a command-not-found.

Report back: where the schedule was registered, and the cron in words. Mention
that the first run only has work to do once there are new Hermes sessions since
the last run.

## Windows (Task Scheduler)

Steps 2–3 above are cron/launchd — Unix only. **On Windows, do not hand-write a
`schtasks` entry and do not use Hermes's native `cronjob`.** Complete the legacy
native-job removal at the start of Step 2, then use the shared helper:

```
memu-hermes schedule install     # register the hourly OS task
memu-hermes schedule verify      # prove a resolvable CLI
memu-hermes schedule status      # last run / next run
memu-hermes schedule uninstall   # remove it
```

`install` writes the prompt plus a small PowerShell wrapper under
`~/.memu/hosts/hermes`, resolves the bundled `hermes` CLI to an absolute path,
and registers the task `{{task_name}}` under an **S4U** principal — hidden,
runs while logged out, and catches up a run missed while the machine was off.
`--interval <minutes>` changes the cadence (default 60). The migration check
above makes sure the pipeline has only the OS scheduler.
Unlike Claude Code or Cursor, Hermes ships its client and CLI together and uses
one runtime/configuration; there is no separate CLI install or headless-auth
step.

After a run, check the log and the session manifest for new turns. A clean
commit removes the run directory, including its job files.

## Notes

- **Leftovers run before prepare.** Finish interrupted Hermes jobs before
  preparing another batch. Each run's `.run.json` identifies its host and
  run ID. Until commit advances the session cursor, another prepare can
  select the same messages again.
- **Idempotent and incremental.** `prepare` tracks a per-session message-count
  cursor in `~/.memu/hosts/hermes/.session_manifest.hermes.json`, keyed by
  session id — messages are append-only per session, so the count-cursor is
  exactly the line cursor the other hosts use.
- **Ordering is load-bearing.** Memory jobs before skill jobs, the
  resource-describe job last. Always ascending numeric order.
- **Host state and run workspaces.** `~/.memu/hosts/hermes/` holds the cursor,
  active-run pointer and logs. Changes are staged separately in each run's
  workspace. The durable backend the hosts share is selected by
  `MEMU_MEMORY_MODE` in `~/.memu/config.env`; local mode uses the `MEMU_DB`
  there.
- **Failure handling.** Stop if prepare or commit fails or the job files
  disagree with the reported count. A job may legitimately produce no edits.
