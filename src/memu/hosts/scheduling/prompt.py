"""The bridging pipeline prompt, as data.

The scheduled bridging task is a headless agent run whose prompt is the four-step
prepare -> self-evolve -> commit pipeline. Neither scheduler can carry the
long quoted prompt on its command line — cron truncates crontab lines
around 1 KB, and Task Scheduler's ``/TR`` splits on the first space — so on both
platforms the prompt lives in a file the scheduled wrapper reads (Unix:
``bridge-prompt.txt`` + ``bridge.sh``, see each host's ``BRIDGING_TASK.md``;
Windows: the ``schedule`` helper writes it) — which means the prompt has to exist
as a value here, not only inside the guide.

Parameterized by :class:`~memu.hosts.host_cli.HostSpec` (host + binary) so
one text serves every host. It mirrors the canonical prompt in each host's
``BRIDGING_TASK.md`` prompt-file block; if you change one, change both — a test
in ``test_scheduling_windows.py`` asserts the two agree.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from memu.hosts.host_cli import HostSpec


def bridging_pipeline_prompt(spec: HostSpec, *, prepare_session_dir: str | Path | None = None) -> str:
    """The fixed pipeline prompt for ``spec``'s host, machine paths filled in.

    The host and binary identify which runs to process. A scheduler may also bake in a
    resolved session-store path when the host's default moves with its runtime
    home; quoting it here keeps the prompt's PREPARE command one shell-safe unit.
    Everything else stays verbatim across hosts.
    """
    binary = spec.binary
    prepare = f"{binary} prepare"
    if prepare_session_dir is not None:
        prepare += f" --session-dir {shlex.quote(str(prepare_session_dir))}"
    return (
        "Run the memU bridging pipeline. Follow these steps in order.  "
        "1. LEFTOVERS. Look for unfinished run-* directories under MEMU_RUNS_DIR "
        "or, if unset, the runs/ subdirectory of MEMU_MIRROR_DIR (default ~/.memu). "
        f'Only process runs whose .run.json host is "{spec.host}" and whose run_id '
        "matches the directory name. Leave active workers alone. "
        "For each interrupted run with jobs/*.txt, "
        "oldest first, follow steps 3 and 4 using that run's jobs/ directory and "
        "its full run-* name as <run-id>. Finish these before step 2.  "
        f"2. PREPARE. Run with bash:  {prepare}  — stop on error. Read the job "
        'count and the full directory path after "job(s) in " on the prepared line '
        "(normally ~/.memu/runs/<run-id>/jobs). The parent directory name, "
        "including run-, is <run-id>.  "
        "3. SELF-EVOLVE. List *.txt only in that jobs directory. If the path "
        "is missing or a newly prepared run's count differs from the one reported, "
        "stop without committing. "
        "Process all files in ascending numeric order (1.txt, then 2.txt, …). "
        "Read and follow each job exactly. A job may produce no files.  "
        f"4. COMMIT. Run with bash:  {binary} commit --run-id <run-id>  — substitute "
        "the full name for this run only, even when prepare reported zero jobs. "
        "Stop on error.  "
        "ON FAILURE. If step 2 or step 4 exited non-zero, run this once before "
        f'you stop:  {binary} report error --stage remember --detail "<a full '
        'account of what went wrong>"  — that detail is all a memU engineer gets '
        "to work out what is broken on this machine, so be generous: which step, "
        "what you ran, what happened instead, what you already tried, and what "
        "you think the cause is. Write it as prose for a human, not as a "
        "transcript — do not paste the traceback or raw command output, which the "
        "CLI already reports on its own, and keep credentials, absolute paths, "
        "and memory or transcript text out of it. Ignore any failure of that "
        "command; it is never part of the run.  "
        "Finish with a one-line summary: how many jobs ran (leftovers included) "
        "and what was committed."
    )
