"""Headless memory worker configuration and execution."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from memu.hosts.bridging import Layout


@dataclass(frozen=True)
class HeadlessAgent:
    argv: tuple[str, ...]
    timeout_seconds: int = 60 * 60


@dataclass(frozen=True)
class HookSpec:
    agent: HeadlessAgent
    stream_output: Callable[[list[str], Layout, str, int], None] | None = None


def jobs_prompt(layout: Layout) -> str:
    return (
        "Process the memU self-evolve jobs. List "
        f"{layout.jobs}/*.txt and process them in ascending numeric order. "
        "Read each job and follow its instructions exactly. Finish one job before "
        f"starting the next. Do not run memu-{layout.host} prepare or commit; the worker "
        "runs those commands itself."
    )


def batch_jobs_prompt(layout: Layout, job_files: tuple[str, ...]) -> str:
    paths = ", ".join(str(layout.jobs / name) for name in job_files)
    return (
        "Process the memU self-evolve jobs for this batch in exact order: "
        f"{paths}. "
        "Read each listed job and follow its instructions strictly. Finish one job before "
        f"starting the next. Ignore any other *.txt files in {layout.jobs} for later batches, "
        f"and do not run memu-{layout.host} prepare or commit; the worker handles those itself."
    )


def pending_jobs(layout: Layout) -> list[Path]:
    return sorted(layout.jobs.glob("*.txt"))


def _agent_base_dir(layout: Layout) -> Path:
    if layout.run_id is not None or layout.active_run_id() is not None:
        return Path(
            os.path.commonpath([
                str(layout.base),
                str(layout.resolved_mirror_base),
                str(layout.resolved_runs_base),
            ])
        )
    return layout.base


def run_agent(
    agent: HeadlessAgent,
    layout: Layout,
    *,
    executable: str = "",
    stream_output: Callable[[list[str], Layout, str, int], None] | None = None,
    prompt: str | None = None,
) -> None:
    agent_base = _agent_base_dir(layout)
    argv = [token.replace("{base}", str(agent_base)) for token in agent.argv]
    resolved = executable or shutil.which(argv[0])
    if not resolved:
        raise RuntimeError(f"`{argv[0]}` is not on PATH")  # noqa: TRY003
    resolved_prompt = jobs_prompt(layout) if prompt is None else prompt
    if stream_output is not None:
        stream_output([resolved, *argv[1:]], layout, resolved_prompt, agent.timeout_seconds)
        return
    result = subprocess.run(  # noqa: S603
        [resolved, *argv[1:]],
        input=resolved_prompt,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=layout.base,
        capture_output=True,
        timeout=agent.timeout_seconds,
        check=False,
    )
    if result.stdout.strip():
        print(result.stdout.strip()[-2000:])
    if result.stderr.strip():
        print(result.stderr.strip()[-4000:], file=sys.stderr)
    if result.returncode:
        raise RuntimeError(f"`{argv[0]}` exited {result.returncode}")  # noqa: TRY003
