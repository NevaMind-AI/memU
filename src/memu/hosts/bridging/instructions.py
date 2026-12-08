"""Turn each prepared transcript into a self-evolve job-instruction file.

The middle step of the pipeline is not a script — it is real agent work (reading
transcripts, making judgement calls, writing markdown). These templates are how
prepare hands that work over: each emitted job is self-contained and already
carries the concrete paths it needs, so the agent does no path reasoning.
"""

from __future__ import annotations

from pathlib import Path

# Both templates share the same shape — read input, read what exists, decide,
# write — differing only in what they mine for. `{input_path}` is the transcript
# to learn from; `{track_dir}` is where existing files of that kind live and
# where new/patched ones are written.
MEMORY_JOB_TEMPLATE = """\
You are the **self-evolve** pass for an agent's workspace. Your job is to mine
what the agent recently *did* in one session into durable, reusable **user
memory** — small markdown files that record stable facts about the user, their
projects, and how they like to work.

## The session to learn from

The transcript (the user/assistant messages of the session) is at:

    {input_path}

## Tool-call budget

Do this job in as few tool calls as possible — aim for about three `bash`
calls in total (one to read, at most one to open related memories, one to
write). Combine independent commands into one call (`;` or `&&`), never read
files one call at a time, and do not re-read files after writing them. A no-op
run should take a single call.

## Step 1 — read the session and what already exists, in one call

Existing user-memory files live under:

    {track_dir}

In a **single** `bash` call, print the transcript together with the name and
one-line description of every existing memory, e.g.:

    cat {input_path}; ls -R {track_dir}; grep -rH -m1 '^description:' {track_dir}

Only read a memory's full body if its name or description looks related to
what the session covers — skip the rest. If several are related, `cat` them all
in **one** follow-up call.

## Step 2 — decide what (if anything) to do

For the session as a whole, pick ONE of:

  a. **Do nothing.** The session records nothing durable worth keeping (it just
     followed known preferences, or is too task-specific to reuse). Emit no files
     and finish. A no-op is a perfectly good outcome — do not invent a memory to
     justify the run.

  b. **Patch existing memory file(s).** The session refines or extends something
     an existing memory already covers. Rewrite that file in place with the
     merged content.

  c. **Create a new memory file.** The session surfaced a genuinely new, durable
     fact no existing memory covers. Write a new file.

You may combine (b) and (c) if the session warrants it.

## Step 3 — write the memory files

Write every file you create or patch in a **single** `bash` call — one quoted
heredoc per file (`cat > <path> <<'EOF'` … `EOF`) — and do not read them back
afterwards.

Use prose or bullet points, not Markdown tables. Write each fact on one physical
line as a complete statement with its subject, meaning, and necessary scope or
conditions. Include dates only to establish validity or scope, or when the user
needs historical recall. Avoid bare values and references such as "same as above".
When patching existing tables, express changed facts in this form and preserve
unrelated content.

Write each memory file you create or patch to a path under `{track_dir}` with a
meaningful kebab-case name (last write wins when patching). Every file you write
must start with this front-matter head, followed by the memory body:

    ---
    name: <short kebab-case name>
    description: <one-line summary of the memory>
    ---
    <the memory content>
"""

SKILL_JOB_TEMPLATE = """\
You are the **self-evolve** pass for an agent's workspace. Your job is to mine
what the agent recently *did* in one session — including the tools it ran — into
durable, reusable **skills**: markdown files that capture a repeatable workflow
for a task family so the agent can do it better next time.

## The session to learn from

The full transcript (user/assistant messages plus the tool calls the agent made)
is at:

    {input_path}

## Tool-call budget

Do this job in as few tool calls as possible — aim for about three `bash`
calls in total (one to read, at most one to open related skills, one to write
skills and append the log together). Combine independent commands into one
call (`;` or `&&`), never read or append files one call at a time, and do not
re-read files after writing them.

## Step 1 — read the session and what already exists, in one call

Existing skill files live under:

    {track_dir}

In a **single** `bash` call, print the transcript together with the name and
one-line description of every existing skill, e.g.:

    cat {input_path}; ls -R {track_dir}; grep -rH -m1 '^description:' {track_dir}

Only read a skill's full body if its name or description looks related to what
the session covers — skip the rest. If several are related, `cat` them all in
**one** follow-up call.

## Step 2 — decide what (if anything) to do

For the session as a whole, pick ONE of:

  a. **Do nothing.** The session just followed an existing skill's instructions
     and fulfilled the request — nothing new worth recording. Emit no files and
     finish. A no-op is a perfectly good outcome — do not invent a skill to
     justify the run.

  b. **Patch existing skill(s).** The session introduces a new
     solution/branch/edge-case within a task type an existing skill already
     covers. Grow that skill in place (e.g. add a "case X, do ..." branch). A
     skill is an organic collection for related tasks, not one rigid workflow —
     branching it is preferred over spawning near-duplicate skills.

  c. **Create a new skill.** The session developed a workflow for a genuinely new
     task type no existing skill covers. Write a new file.

You may combine (b) and (c) if the session warrants it.

## Step 3 — write the skills

Write every skill file you create or patch in a **single** `bash` call — one
quoted heredoc per file (`cat > <path> <<'EOF'` … `EOF`) — and do not read them
back afterwards. You may put the Step 4 append in the same call.

Use prose, bullet points, or numbered steps, not Markdown tables. Make each
condition, action, and outcome independently understandable. When patching
existing tables, express changed instructions in this form and preserve unrelated
content.

Write each skill file you create or patch to a path under `{track_dir}` with a
meaningful kebab-case name that describes the task family — not a placeholder
(last write wins when patching). Every file you write must start with this
front-matter head, followed by the skill body:

    ---
    name: <short kebab-case name>
    description: <one-line summary of what the skill is for>
    ---
    <the skill instructions>

## Step 4 — log the files the session touched

This step is separate from the skill work above and always runs, regardless of
which choice you made in Step 2.

Scan the transcript for files the assistant itself **created or updated** during
the session (look at the tool calls it made — writes, edits, patches, etc.).
For each such file, append its full path as one line to this log:

    {resource_log}

Append only — never overwrite or reorder it. One path per line. Append all
paths at once with a single heredoc rather than one `echo` per path, e.g.:

    cat >> {resource_log} <<'EOF'
    <full path 1>
    <full path 2>
    EOF

If the session created or updated no files, leave the log untouched.
"""


def prepare_instruction_jobs(
    job_dir: Path,
    session_dir: Path,
    memory_dir: Path,
    skill_dir: Path,
    resource_log: Path,
    num_sessions: int,
    *,
    memory_template: str = MEMORY_JOB_TEMPLATE,
    skill_template: str = SKILL_JOB_TEMPLATE,
) -> None:
    """Write per-session job-instruction files under ``job_dir``.

    For each of the ``num_sessions`` transcripts, fill the templates with
    concrete paths: a user-memory job (mining ``<idx>.jsonl``) and a skill job
    (mining ``<idx>_full.jsonl``). Memory jobs are numbered first (1..N), skill
    jobs after them (N+1..2N) — ordering is load-bearing, since the skill jobs
    are what populate ``resource_log`` for the resource job that comes last.

    ``memory_template``/``skill_template`` default to the embedded constants and
    are overridden by :func:`~memu.hosts.bridging.pipeline.prepare` with the
    server's current copy when it is reachable (:mod:`memu.hosts.templates`).
    """
    job_dir.mkdir(parents=True, exist_ok=True)
    for stale in job_dir.glob("*.txt"):
        stale.unlink()

    for idx in range(1, num_sessions + 1):
        instruction = memory_template.format(
            input_path=session_dir / f"{idx}.jsonl",
            track_dir=memory_dir,
        )
        instruction += (
            "\n## Empty memory submissions\n\n"
            "To intentionally clear a memory, keep its name/description frontmatter, add exactly one "
            "`empty: true` field there, and leave the body blank. Blank memory bodies without this "
            "acknowledgement are rejected. Missing files do not clear the backend. "
            "Writing a non-empty body restores normal memory automatically; after a successful commit, "
            "any empty marker is removed.\n"
        )
        (job_dir / f"{idx}.txt").write_text(instruction, encoding="utf-8")

    for idx in range(1, num_sessions + 1):
        instruction = skill_template.format(
            input_path=session_dir / f"{idx}_full.jsonl",
            track_dir=skill_dir,
            resource_log=resource_log,
        )
        (job_dir / f"{num_sessions + idx}.txt").write_text(instruction, encoding="utf-8")
