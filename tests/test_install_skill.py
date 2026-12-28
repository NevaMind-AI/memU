"""Regenerate the public skill with `uv run python tests/test_install_skill.py`."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "SKILL.md"
PUBLIC_COMMAND = "pip install --upgrade memu-cli"


def render(command: str = PUBLIC_COMMAND, configuration: str = "") -> str:
    text = (ROOT / "SKILL.template.md").read_text(encoding="utf-8")
    for slot, value in (("{{skill_install_command}}", command), ("{{skill_configuring_staging}}", configuration)):
        assert text.count(slot) == 1
        text = text.replace(slot, value)
    assert "{{" not in text and "}}" not in text
    return text


def test_public_skill() -> None:
    text = render()
    assert OUTPUT.read_text(encoding="utf-8") == text
    assert text.count(PUBLIC_COMMAND) == 1
    assert "staging" not in text.lower()


def test_skill_injection_order() -> None:
    command = "pip install memu-cli==1.0b1"
    config = "\n\n### Configure endpoints\n\n<your-binary> config --cloud --cloud-base-url https://example.invalid/"
    for package, settings in ((PUBLIC_COMMAND, ""), (command, config)):
        text = render(package, settings)
        start = text.index(package) + len(package)
        if settings:
            assert PUBLIC_COMMAND not in text
            assert start < text.index(settings)
            start = text.index(settings) + len(settings)
        for action in ("init", "docs install", "install"):
            assert start < text.index(f"<your-binary> {action}")


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
