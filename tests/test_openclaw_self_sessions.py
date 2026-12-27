"""OpenClaw hook runs exclude worker sessions and non-person session keys."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from memu.hosts.bridging import self_sessions
from memu.hosts.bridging.layout import Layout
from memu.hosts.openclaw import cli, memorize_hook
from memu.hosts.openclaw.cli import SPEC as OPENCLAW_SPEC


def test_openclaw_spec_uses_hook_backend() -> None:
    assert OPENCLAW_SPEC.binary == "memu-openclaw"
    assert OPENCLAW_SPEC.schedule_backend == "hook"
    assert OPENCLAW_SPEC.hook is not None


@pytest.mark.parametrize(
    ("session_key", "expected"),
    [
        ("", True),
        ("agent:main:main", True),
        ("agent:main:discord:channel:123", True),
        ("agent:main:subagent:abc", False),
        ("agent:main:cron:job-1:run:r1", False),
        ("agent:main:boot:startup", False),
        ("agent:main:acp:task", False),
        ("hook:webhook-1", False),
        ("agent:main:explicit:model-run-1", False),
    ],
)
def test_openclaw_person_session_key_filter(session_key: str, expected: bool) -> None:
    assert memorize_hook.is_person_session_key(session_key) is expected


def test_openclaw_stream_agent_records_emitted_session_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout = Layout.default("openclaw", tmp_path)

    def fake_stream(argv, lyt, prompt, timeout, *, env, on_output, stdin):
        assert lyt == layout
        assert env[self_sessions.BRIDGING_RUN_ENV] == "1"
        on_output(json.dumps({"agentId": "main", "sessionId": "worker-real-123"}) + "\n")

    monkeypatch.setattr(memorize_hook.worker, "stream_agent", fake_stream)
    memorize_hook.stream_agent(["openclaw", "agent", "--json"], layout, "Process jobs", 60)

    recorded = self_sessions.load(layout.self_sessions)
    assert "main/worker-real-123" in recorded
    assert any(item.startswith("main/memu-bridging-") for item in recorded)


def test_openclaw_memorize_hook_skips_known_self_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout = Layout.default("openclaw", tmp_path)
    self_sessions.remember(layout.self_sessions, "main/worker-1")
    monkeypatch.delenv(self_sessions.BRIDGING_RUN_ENV, raising=False)
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps({
                "hook_event_name": "openclaw_internal",
                "agent_id": "main",
                "session_key": "agent:main:main",
                "session_id": "worker-1",
            })
        ),
    )
    monkeypatch.setattr(memorize_hook, "launch_background", lambda *a: pytest.fail("must not launch"))

    assert cli.main(["memorize-hook", "--base-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {}
