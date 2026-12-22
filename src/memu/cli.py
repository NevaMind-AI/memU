"""Command-line interface for memU.

A thin wrapper over the configured agentic memory backend exposing
``retrieve`` (progressive, LLM-free), ``list-files``, and ``commit``. Local
mode persists state through a SQLite database (``--db``, default
``./data/memu.sqlite3``); cloud mode forwards the same operations to the memU
v4 API.

Configuration mirrors the library defaults; every flag also reads a ``MEMU_*``
environment variable so CI/agents can configure once and pass only the command.

Usage:
    memu retrieve "What are this user's launch preferences?"
    memu list-files
    memu commit results.json
    memu memorize instructions
    memu memorize prepare session.json
    memu memorize commit <run-id>
    memu memorize discard <run-id>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Coroutine
from importlib.resources import files
from typing import Any

from memu import events
from memu.agentic_backend import AgenticMemoryBackend
from memu.app.memorize.input import MemorizeInput
from memu.app.memorize.lifecycle import (
    MemorizeWorkspace,
    PreparedMemorizeRun,
    commit_memorize,
    prepare_memorize,
)
from memu.env import build_agentic_memory_backend_from_env, embedding_provider, env, memory_mode
from memu.hosts.bridging.resources import verify_resource_log
from memu.hosts.bridging.self_sessions import BRIDGING_RUN_ENV

MEMORIZE_WORKSPACE = "~/.memu/developer"
MAX_MEMORIZE_SESSIONS = 10
# Codex workers carry only their own marker; every other host sets BRIDGING_RUN_ENV.
BACKGROUND_RUN_ENVS = (BRIDGING_RUN_ENV, "MEMU_CODEX_MEMORIZE")


def _env(name: str, default: str) -> str:
    # Falls through to ~/.memu/config.toml before the default, so the CLI and the
    # host adapters resolve the same store — see memu.env.
    return env(name, default) or default


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("local service options (env var in parens; ignored in cloud mode)")
    group.add_argument(
        "--provider",
        default=embedding_provider(),
        help="Embedding provider id, e.g. openai, jina, voyage (MEMU_EMBED_PROVIDER)",
    )
    group.add_argument(
        "--embed-model",
        default=env("MEMU_EMBED_MODEL"),
        help="Embedding model override; defaults to the provider's default (MEMU_EMBED_MODEL)",
    )
    group.add_argument(
        "--base-url",
        default=env("MEMU_BASE_URL"),
        help="API base URL override (MEMU_BASE_URL)",
    )
    group.add_argument(
        "--api-key",
        default=env("MEMU_API_KEY"),
        help="API key value or env-var name; defaults to the provider's env var, e.g. OPENAI_API_KEY (MEMU_API_KEY)",
    )
    group.add_argument(
        "--db",
        help="SQLite file path, postgres:// DSN, or ':memory:' (MEMU_DB)",
    )
    parser.add_argument("--json", action="store_true", help="Print the raw JSON response")


def _build_backend(args: argparse.Namespace) -> AgenticMemoryBackend:
    profile: dict[str, Any] = {"provider": args.provider}
    if args.embed_model:
        profile["embed_model"] = args.embed_model
    if args.base_url:
        profile["base_url"] = args.base_url
    if args.api_key:
        profile["api_key"] = args.api_key
    return build_agentic_memory_backend_from_env(
        local_embedding_profile=profile,
        local_database=args.db if args.db is not None else _env("MEMU_DB", "./data/memu.sqlite3"),
    )


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


async def _cmd_retrieve(args: argparse.Namespace) -> int:
    backend = _build_backend(args)
    result = await backend.progressive_retrieve(args.query)
    _print_json(result)
    return 0


async def _cmd_list_files(args: argparse.Namespace) -> int:
    backend = _build_backend(args)
    # "list-files" shows everything, so follow next_cursor across pages (ADR 0014)
    # and gather the full set before printing.
    #
    # The same `memory_list` action the bridging store mirror records (ADR 0016),
    # with two things it cannot carry. This is the core `memu` binary, which has no
    # host at all, so `agent_platform` is `none` and there is no session — both
    # already the defined answer for this binary, not a gap. And nothing on this
    # path flushes: a hand-run command must not block on a POST, and unlike the
    # bridging pair this one has no reason to be the last thing that ever runs, so
    # the event waits in the spool for whichever run drains it next.
    files: list[dict[str, Any]] = []
    cursor: str | None = None
    started = time.monotonic()
    try:
        while True:
            result = await backend.list_all_recall_files(cursor=cursor)
            files.extend(result.get("recall_files", []))
            cursor = result.get("next_cursor")
            if not cursor:
                break
    except Exception:
        events.record_list(started=started, listed=len(files), success=False)
        raise
    events.record_list(started=started, listed=len(files), success=True)

    if args.json:
        _print_json({"recall_files": files})
        return 0
    print(f"{len(files)} recall file(s)")
    for f in files:
        print(f"  - {f.get('track')}/{f.get('name')}: {f.get('description') or ''}")
    return 0


async def _cmd_commit(args: argparse.Namespace) -> int:
    if args.payload == "-":
        payload = json.load(sys.stdin)
    else:
        path = pathlib.Path(args.payload).expanduser()
        if not path.exists():
            print(f"error: no such file: {path}", file=sys.stderr)
            return 2
        payload = json.loads(path.read_text(encoding="utf-8"))
    backend = _build_backend(args)
    result = await backend.commit_results(
        recall_files=payload.get("recall_files"),
        resource=payload.get("resource"),
        user=payload.get("user"),
    )
    if args.json:
        _print_json(result)
        return 0
    recall_files = result.get("recall_files", [])
    resources = result.get("resources", [])
    print(f"committed {len(recall_files)} recall file(s) and {len(resources)} resource(s)")
    for f in recall_files:
        print(f"  - {f.get('track')}/{f.get('name')}")
    return 0


def _memorize_workspace(run_id: str | None = None) -> MemorizeWorkspace:
    """Allocate a private run, or resolve an existing id within the runs root."""
    root = (pathlib.Path(MEMORIZE_WORKSPACE).expanduser() / "runs").resolve()
    if run_id is None:
        root.mkdir(parents=True, exist_ok=True)
        return MemorizeWorkspace(pathlib.Path(tempfile.mkdtemp(prefix="run-", dir=root)))
    if not re.fullmatch(r"run-[a-z0-9_]{1,64}", run_id):
        msg = "invalid memorize run id"
        raise ValueError(msg)
    path = root / run_id
    if path.is_symlink() or path.resolve() != path:
        msg = "memorize run must be a directory directly below the runs root"
        raise ValueError(msg)
    if not path.is_dir():
        msg = f"no such memorize run: {run_id}"
        raise FileNotFoundError(msg)
    return MemorizeWorkspace(path)


def _memorize_commit_command(run_id: str) -> str:
    return f"memu memorize commit {run_id}"


def _memorize_executor_prompt(prepared: PreparedMemorizeRun) -> str:
    jobs = "\n".join(f"{index}. {path}" for index, path in enumerate(prepared.jobs, start=1))
    return (
        "Process this prepared memU self-evolve run in one agent session.\n"
        "Read and carry out every job file below in the listed order:\n"
        f"{jobs}\n"
        "Run one job at a time. Do not parallelize, skip, or reorder jobs. "
        "If any job fails, stop and report failure. Do not run `memu memorize commit`. "
        "Report success only after every job has completed."
    )


def _read_memorize_input(payload: str) -> MemorizeInput:
    if payload == "-":
        data = json.load(sys.stdin)
    else:
        path = pathlib.Path(payload).expanduser()
        if not path.exists():
            msg = f"no such file: {path}"
            raise FileNotFoundError(msg)
        data = json.loads(path.read_text(encoding="utf-8"))
    return MemorizeInput.model_validate(data)


async def _cmd_memorize_prepare(args: argparse.Namespace) -> int:
    payloads: list[str] = args.payloads
    if len(payloads) > MAX_MEMORIZE_SESSIONS:
        print(f"error: at most {MAX_MEMORIZE_SESSIONS} payload files are allowed", file=sys.stderr)
        return 2
    if "-" in payloads and len(payloads) != 1:
        print("error: stdin payload cannot be combined with files", file=sys.stderr)
        return 2
    for payload in payloads:
        if payload != "-" and not pathlib.Path(payload).expanduser().exists():
            print(f"error: no such file: {pathlib.Path(payload).expanduser()}", file=sys.stderr)
            return 2
    memorize_inputs = [_read_memorize_input(payload) for payload in payloads]
    backend = _build_backend(args)
    workspace = _memorize_workspace()
    run_id = workspace.base.name
    verify_command = f"memu memorize verify-resources {run_id}"
    try:
        prepared = await prepare_memorize(
            memorize_inputs,
            workspace,
            backend,
            verify_command=verify_command,
            local_database=args.db if memory_mode() == "local" else None,
        )
    except BaseException:
        # No executor has received this freshly allocated run yet.
        shutil.rmtree(workspace.base)
        raise

    executor_prompt = _memorize_executor_prompt(prepared)
    if args.json:
        response: dict[str, Any] = {
            "run_id": run_id,
            "workspace": str(workspace.base),
            "jobs": [str(path) for path in prepared.jobs],
            "executor_prompt": executor_prompt,
            "next_command": _memorize_commit_command(run_id),
        }
        transcripts = [
            {"memory_path": str(item.memory_path), "skill_path": str(item.skill_path)} for item in prepared.transcripts
        ]
        response["transcript" if len(transcripts) == 1 else "transcripts"] = (
            transcripts[0] if len(transcripts) == 1 else transcripts
        )
        _print_json(response)
        return 0

    print("prepared developer session")
    print(f"  {len(prepared.jobs)} job(s)")
    print(f"  run_id: {run_id}")
    print(f"  workspace: {workspace.base}")
    print("run one external agent session with this prompt:")
    print(executor_prompt)
    print("after the agent reports success, run:")
    print(f"  {_memorize_commit_command(run_id)}")
    return 0


def _apply_prepared_database(workspace: MemorizeWorkspace, args: argparse.Namespace) -> None:
    """Resolve the prepare-time override before opening or creating any database."""
    if not workspace.active_run.is_file():
        return
    marker = json.loads(workspace.active_run.read_text(encoding="utf-8"))
    if "local_database" not in marker:
        return
    if memory_mode() != "local":
        msg = "this run was prepared with a local --db; switch back to local mode before committing"
        raise ValueError(msg)
    if args.db is not None:
        return
    if marker["local_database"] is None:
        msg = "the connection string was not saved; repeat --db from prepare to commit this run"
        raise ValueError(msg)
    args.db = marker["local_database"]


async def _cmd_memorize_commit(args: argparse.Namespace) -> int:
    workspace = _memorize_workspace(args.run_id)
    _apply_prepared_database(workspace, args)
    result = await commit_memorize(workspace, _build_backend(args))
    try:
        shutil.rmtree(workspace.base)
    except OSError as exc:
        msg = f"run {args.run_id} committed, but cleanup failed; use memu memorize discard {args.run_id}: {exc}"
        raise RuntimeError(msg) from exc
    if args.json:
        _print_json(result)
        return 0

    recall_files = result.get("recall_files", [])
    resources = result.get("resources", [])
    print(f"committed {len(recall_files)} recall file(s) and {len(resources)} resource(s)")
    for recall_file in recall_files:
        print(f"  - {recall_file.get('track')}/{recall_file.get('name')}")
    return 0


async def _cmd_memorize_verify_resources(args: argparse.Namespace) -> int:
    workspace = _memorize_workspace(args.run_id)
    if not workspace.active_run.is_file():
        msg = "memorize workspace has no active run"
        raise RuntimeError(msg)
    kept = verify_resource_log(workspace.resource_log, workspace.resources)
    print(f"verified {kept} resource(s)")
    return 0


async def _cmd_memorize_instructions(_args: argparse.Namespace) -> int:
    # A background worker can see the same installed skill as the user's session.
    # Give it nothing to follow, so memorizing never starts another memorize run.
    if any(os.environ.get(name, "").strip() for name in BACKGROUND_RUN_ENVS):
        print("This is a memU background run. Do not start active memorization; continue the current job.")
        return 0
    print(files("memu.app.memorize").joinpath("INSTRUCTIONS.md").read_text(encoding="utf-8"), end="")
    return 0


async def _cmd_memorize_discard(args: argparse.Namespace) -> int:
    workspace = _memorize_workspace(args.run_id)
    shutil.rmtree(workspace.base)
    if args.json:
        _print_json({"run_id": args.run_id, "discarded": True})
    else:
        print(f"discarded memorize run {args.run_id}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memu",
        description="memU — personal memory as files. Commit prepared memory, retrieve context.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "retrieve",
        aliases=["search"],
        help="Single-shot embedding retrieval over segments/files/resources (LLM-free, fast)",
    )
    p.add_argument("query", help="Natural-language query")
    _add_common_options(p)
    p.set_defaults(handler=_cmd_retrieve)

    p = sub.add_parser("list-files", help="List every recall file across the memory and skill tracks")
    _add_common_options(p)
    p.set_defaults(handler=_cmd_list_files)

    p = sub.add_parser(
        "commit",
        help="Persist externally-prepared recall files and resources from a JSON payload",
    )
    p.add_argument(
        "payload",
        help='JSON file (or "-" for stdin) shaped {"recall_files": [...], "resource": [...]}',
    )
    _add_common_options(p)
    p.set_defaults(handler=_cmd_commit)

    memorize = sub.add_parser(
        "memorize",
        help="Turn developer-supplied conversations into external self-evolve jobs",
    )
    memorize_actions = memorize.add_subparsers(dest="memorize_action", required=True)

    p = memorize_actions.add_parser("instructions", help="Print the agent guide for saving memory on request")
    p.set_defaults(handler=_cmd_memorize_instructions)

    p = memorize_actions.add_parser("prepare", help="Prepare self-evolve jobs from 1-10 conversation sessions")
    p.add_argument("payloads", nargs="+", help='1-10 MemorizeInput JSON files, or "-" for stdin')
    _add_common_options(p)
    p.set_defaults(handler=_cmd_memorize_prepare)

    p = memorize_actions.add_parser("commit", help="Commit a prepared self-evolve run and remove its directory")
    p.add_argument("run_id", help="Run id returned by prepare")
    _add_common_options(p)
    p.set_defaults(handler=_cmd_memorize_commit)

    p = memorize_actions.add_parser(
        "verify-resources",
        help="Internal: verify files logged by generated skill jobs",
    )
    p.add_argument("run_id", help="Run id returned by prepare")
    p.set_defaults(handler=_cmd_memorize_verify_resources)

    p = memorize_actions.add_parser("discard", help="Remove a run after its executor has stopped, without committing")
    p.add_argument("run_id", help="Run id returned by prepare")
    p.add_argument("--json", action="store_true", help="Print the raw JSON response")
    p.set_defaults(handler=_cmd_memorize_discard)

    return parser


def main(argv: list[str] | None = None) -> int:
    # Piped stdio on Windows falls back to the ANSI code page (gbk, cp1252, …),
    # which cannot encode retrieved memory content printed raw (ensure_ascii=False)
    # — and agents read every command through a pipe. Force UTF-8; on UTF-8 stdio
    # it's a no-op.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], Coroutine[Any, Any, int]] = args.handler
    try:
        return asyncio.run(handler(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if env("MEMU_DEBUG") == "1":
            raise
        print(f"error: {exc} (set MEMU_DEBUG=1 for a traceback)", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
