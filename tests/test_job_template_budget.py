"""The embedded job templates stay format-safe and keep their tool-call batching guidance."""

from __future__ import annotations

import pytest

from memu.hosts import templates
from memu.hosts.bridging.instructions import MEMORY_JOB_TEMPLATE, SKILL_JOB_TEMPLATE
from memu.hosts.bridging.resources import RESOURCE_JOB_TEMPLATE

EMBEDDED = {
    templates.MEMORY_JOB: MEMORY_JOB_TEMPLATE,
    templates.SKILL_JOB: SKILL_JOB_TEMPLATE,
    templates.RESOURCE_JOB: RESOURCE_JOB_TEMPLATE,
}


@pytest.mark.parametrize("name", sorted(EMBEDDED))
def test_embedded_template_is_valid(name: str) -> None:
    text = EMBEDDED[name]
    keys = templates.REQUIRED_KEYS[name]
    assert templates._valid(text, keys)
    rendered = text.format(**{key: f"/tmp/{key}" for key in keys})
    assert "{" not in rendered.replace("{{", "")


@pytest.mark.parametrize("name", sorted(EMBEDDED))
def test_embedded_template_asks_for_batched_tool_calls(name: str) -> None:
    text = EMBEDDED[name]
    assert "## Tool-call budget" in text
    assert "**single** `bash` call" in text


def test_skill_job_appends_resource_log_in_one_heredoc() -> None:
    rendered = SKILL_JOB_TEMPLATE.format(input_path="/in", track_dir="/skill", resource_log="/log")
    assert "cat >> /log <<'EOF'" in rendered
    assert 'echo "<full path>" >> /log' not in rendered
