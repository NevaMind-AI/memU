from __future__ import annotations

import json
from importlib.resources import files

import pytest

from memu import config_file
from memu.hosts import installation, instruction, templates
from memu.hosts.hooks.admission import workspace_lock
from memu.hosts.pi import hook_install, install
from memu.hosts.pi.cli import main


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "agent"
    home.mkdir()
    base = tmp_path / "state"
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(home))
    monkeypatch.setattr(install.shutil, "which", lambda _: "pi")
    monkeypatch.setattr(config_file, "read", lambda: {"MEMU_MEMORY_MODE": "cloud", "MEMU_CLOUD_API_KEY": "test"})
    monkeypatch.setattr(installation.events, "record", lambda *a, **k: None)
    calls = []

    async def command(argv):
        calls.append(argv)
        return 0

    monkeypatch.setattr(install, "_command", command)
    return home, base, calls


def invoke(machine, *args):
    return main(["install", "--non-interactive", "--base-dir", str(machine[1]), *args])


def test_install_is_idempotent_cleans_owned_legacy_and_preserves_pi_configuration(machine, capsys):
    home, base, calls = machine
    settings = home / "settings.json"
    auth = home / "auth.json"
    settings.write_text('{"defaultModel":"luna"}', encoding="utf-8")
    auth.write_text('{"private":"preserved"}', encoding="utf-8")
    rules = home / "AGENTS.md"
    rules.write_text(instruction.patch("# User instructions\n", "memu-pi", skill=True), encoding="utf-8")
    override_rules = home / "AGENTS.override.md"
    override_rules.write_text(instruction.patch("# Override instructions\n", "memu-pi"), encoding="utf-8")
    instruction.install_skill(home / "skills", "memu-pi")
    foreign = home / "extensions/other.ts"
    foreign.parent.mkdir()
    foreign.write_text("// another extension", encoding="utf-8")
    base.mkdir()
    cursor = base / "cursor.json"
    cursor.write_text("preserved", encoding="utf-8")
    before = {p: p.read_bytes() for p in (settings, auth, foreign, cursor)}
    assert invoke(machine, "--json") == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [row["stage"] for row in rows if row["status"] == "passed"] == [1, 2, 3]
    assert all(row["total_stages"] == 3 for row in rows)
    assert rows[-1]["complete"] is True
    assert rows[-1]["hook_verification"] == "local_extension_readback"
    assert "/reload" in rows[-1]["notice"]
    assert rules.read_text(encoding="utf-8") == "# User instructions\n"
    assert override_rules.read_text(encoding="utf-8") == "# Override instructions\n"
    assert not (home / "skills/memu-retrieve").exists()
    destination = home / "extensions/memu-retrieval.ts"
    original = destination.read_bytes()
    assert invoke(machine, "--json") == 0
    assert destination.read_bytes() == original
    assert all(p.read_bytes() == content for p, content in before.items())
    assert calls == [["doctor", "--backend-only"], ["doctor", "--backend-only"]]


@pytest.mark.parametrize("reason", ["skill-extra", "skill-edited", "block-edited", "override-edited"])
def test_install_blocks_before_mutation_on_unowned_legacy_retrieval(machine, capsys, reason):
    home, _, calls = machine
    rules = home / "AGENTS.md"
    override_rules = home / "AGENTS.override.md"
    if reason in {"skill-extra", "skill-edited"}:
        skill = home / "skills/memu-retrieve/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "Edited skill" if reason == "skill-edited" else instruction.skill_document("memu-pi"),
            encoding="utf-8",
        )
        if reason == "skill-extra":
            (skill.parent / "notes.txt").write_text("user notes", encoding="utf-8")
    elif reason == "block-edited":
        rules.write_text(
            instruction.patch("# User\n", "memu-pi").replace("Before answering", "Custom"), encoding="utf-8"
        )
    else:
        override_rules.write_text(
            instruction.patch("# User\n", "memu-pi").replace("Before answering", "Custom"), encoding="utf-8"
        )
    assert invoke(machine, "--json") == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "blocked"
    assert not (home / "extensions/memu-retrieval.ts").exists()
    assert not calls


@pytest.mark.parametrize("condition", ["missing-pi", "foreign-file", "backend"])
def test_install_stops_before_hook_mutation(machine, monkeypatch, capsys, condition):
    home, _, calls = machine
    target = home / "extensions/memu-retrieval.ts"
    if condition == "missing-pi":
        monkeypatch.setattr(install.shutil, "which", lambda _: None)
    elif condition == "foreign-file":
        target.parent.mkdir()
        target.write_text("// user file", encoding="utf-8")
    else:

        async def failed(argv):
            return 1

        monkeypatch.setattr(install, "_command", failed)
    assert invoke(machine, "--json") == 2
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "blocked"
    if condition == "foreign-file":
        assert target.read_text(encoding="utf-8") == "// user file"
    else:
        assert not target.exists()
    if condition != "backend":
        assert not calls


@pytest.mark.parametrize("language,heading", [("en", "Welcome to memU"), ("zh", "欢迎安装 memU")])
def test_install_has_three_stage_localized_progress(machine, capsys, language, heading):
    assert invoke(machine, "--language", language) == 0
    text = capsys.readouterr().out
    assert heading in text
    assert "3/3" in text
    assert "/5" not in text


def test_readback_failure_is_not_reported_as_complete(machine, monkeypatch, capsys):
    home, _, _ = machine
    path = home / "extensions/memu-retrieval.ts"
    path.parent.mkdir()
    path.write_text("not the expected content", encoding="utf-8")
    monkeypatch.setattr(install, "_check_files", lambda: None)
    monkeypatch.setattr(hook_install, "install", lambda _: path)
    assert invoke(machine, "--json") == 1
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[-1]["complete"] is False
    assert rows[-1]["status"] == "failed"


@pytest.mark.parametrize("filename", ["INSTALL.md", "UNINSTALL.md"])
def test_pi_guides_use_the_installed_extension_contract(tmp_path, monkeypatch, filename):
    embedded = (files("memu.hosts.pi") / filename).read_text(encoding="utf-8")
    assert templates._valid_host_doc("pi", filename, embedded)
    old = " ".join("{{" + name + "}}" for name in templates.DOC_REQUIRED_TOKENS)
    monkeypatch.setenv("MEMU_DOCS_BASE_URL", "https://example.invalid")
    monkeypatch.setattr(templates, "_get", lambda _: old)
    monkeypatch.setattr(templates, "_docs_cache_dir", lambda _: tmp_path)
    (tmp_path / filename).write_text(old, encoding="utf-8")
    assert templates.resolve_doc("pi", filename, embedded) == embedded


def test_cli_uninstall_preserves_data_and_is_idempotent(machine, capsys):
    home, base, _ = machine
    hook_install.install(base)
    preserved = home / "auth.json"
    preserved.write_text("private settings", encoding="utf-8")
    for expected in (1, 0):
        assert main(["uninstall", "--json"]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["removed"] == expected
        assert "/reload" in result["notice"]
        assert preserved.read_text(encoding="utf-8") == "private settings"
    foreign = home / "extensions/memu-retrieval.ts"
    foreign.write_text("user extension", encoding="utf-8")
    assert main(["uninstall"]) == 1
    assert foreign.read_text(encoding="utf-8") == "user extension"


def test_cli_uninstall_respects_extension_lock(machine):
    home, base, _ = machine
    destination = hook_install.install(base)
    lock = home / ".memu-hooks-lock"
    lock.mkdir()
    with workspace_lock(lock) as acquired:
        assert acquired
        assert main(["uninstall"]) == 2
    assert destination.exists()
