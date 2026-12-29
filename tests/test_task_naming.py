"""One task-name source feeds every scheduler guide and lifecycle."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import pytest

from memu.hosts import templates
from memu.hosts.claude_code.cli import SPEC as CLAUDE
from memu.hosts.codex.cli import SPEC as CODEX
from memu.hosts.cursor.cli import SPEC as CURSOR
from memu.hosts.hermes.cli import SPEC as HERMES
from memu.hosts.host_cli import HostSpec, build_parser
from memu.hosts.openclaw.cli import SPEC as OPENCLAW
from memu.hosts.pi.cli import SPEC as PI
from memu.hosts.workbuddy.cli import SPEC as WORKBUDDY

SPECS = (CLAUDE, CURSOR, HERMES, CODEX, OPENCLAW, WORKBUDDY, PI)


@pytest.mark.parametrize("spec", SPECS, ids=lambda spec: spec.host)
def test_lifecycle_commands_are_direct(spec: HostSpec) -> None:
    parser = build_parser(spec)
    for verb in ("install", "uninstall"):
        assert callable(parser.parse_args([verb]).handler)
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(["docs", verb])
        assert exc.value.code == 2
        assert not (files(spec.package) / f"{verb.upper()}.md").is_file()


@pytest.mark.parametrize("spec", SPECS, ids=lambda spec: spec.host)
def test_task_doc_frontmatter_is_derived_from_current_name(spec: HostSpec) -> None:
    assert spec.task_doc_name == f"create-{spec.task_name}-task"


def test_host_doc_renderer_rejects_unknown_or_unclosed_tokens() -> None:
    with pytest.raises(ValueError, match="unknown host-doc token"):
        CLAUDE.render_doc("{{something_else}}")
    with pytest.raises(ValueError, match="unresolved host-doc token"):
        CLAUDE.render_doc("{{task_name}")


def test_remote_doc_without_naming_contract_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMU_DOCS_BASE_URL", "https://example.test/docs")
    monkeypatch.setattr(templates, "_get", lambda url: "# Old guide\nUse `memu-remember`.\n")

    assert templates.fetch_doc("codex", "BRIDGING_TASK.md") is None


def test_valid_remote_doc_is_cached_then_rendered(monkeypatch: pytest.MonkeyPatch) -> None:
    source = (
        "---\nname: {{task_doc_name}}\ndescription: test\n---\n"
        "Current {{task_name}}; former {{former_task_names}}; all {{all_task_names}}.\n"
    )
    monkeypatch.setenv("MEMU_DOCS_BASE_URL", "https://example.test/docs")
    monkeypatch.setattr(templates, "_get", lambda url: source)

    resolved = templates.resolve_doc(CODEX.host, "BRIDGING_TASK.md", "unused")

    assert CODEX.task_name in CODEX.render_doc(resolved)
    assert (templates._docs_cache_dir(CODEX.host) / "BRIDGING_TASK.md").read_text(encoding="utf-8") == source


def test_codex_task_guide_stays_empty_without_remote_or_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from memu.hosts.codex.cli import main

    assert (files(CODEX.package) / "BRIDGING_TASK.md").read_bytes() == b""
    cache = tmp_path / "BRIDGING_TASK.md"
    old = "Current {{task_name}}; former {{former_task_names}}; all {{all_task_names}}.\nCreate a recurring task.\n"
    cache.write_text(old, encoding="utf-8")
    monkeypatch.setattr(templates, "_docs_cache_dir", lambda _: tmp_path)

    def unexpected_fetch(_url: str) -> str:
        pytest.fail("A disabled guide must not fetch remote instructions")

    monkeypatch.setattr(templates, "_get", unexpected_fetch)
    assert main(["docs", "task"]) == 0
    assert capsys.readouterr().out.strip() == ""
    assert cache.read_text(encoding="utf-8") == old
