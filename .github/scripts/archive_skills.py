# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Stage CLI skills, Dashboard templates and their version index for VitePress."""

import json
import subprocess
from pathlib import Path
from typing import Any

from release_cli import PREFIX, api, published_versions, valid_release

INSTALL = b"<!-- skill_install_command -->"
CONFIG = b"<!-- skill_configuring_staging -->"
INSTALL_BLOCK = INSTALL + b"\n```sh\npip install --upgrade memu-cli\n```"


def write_skill(data: bytes, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_bytes(data)
    template = directory / "SKILL.template.md"
    if INSTALL not in data and CONFIG not in data:
        template.unlink(missing_ok=True)
        return
    if data.count(INSTALL) != 1 or data.count(CONFIG) != 1 or INSTALL_BLOCK not in data or b"{{" in data:
        message = f"Invalid skill template markers or install block in {directory}/SKILL.md"
        raise ValueError(message)
    rendered = data.replace(INSTALL_BLOCK, b"```sh\n{{skill_install_command}}\n```")
    template.write_bytes(rendered.replace(CONFIG, b"{{skill_configuring_staging}}"))


def copy_skill(ref: str, directory: Path) -> None:
    data = subprocess.check_output(["git", "cat-file", "blob", f"{ref}:SKILL.md"])  # noqa: S603, S607
    write_skill(data, directory)


def archive(releases: list[dict[str, Any]], output: Path) -> None:
    copy_skill("HEAD", output / "main")
    versions = []
    channels = {}
    for version, release in published_versions(releases):
        tag = release["tag_name"]
        if not valid_release(tag.removeprefix(PREFIX), version):
            continue
        copy_skill(f"refs/tags/{tag}", output / str(version))
        versions.append(version)

        if not version.is_prerelease and not release["prerelease"]:
            channel = "stable"
        elif version.pre and version.pre[0] == "b" and release["prerelease"]:
            channel = "beta"
        else:
            continue
        if channel not in channels or version > channels[channel]:
            channels[channel] = version

    for channel, version in channels.items():
        write_skill((output / str(version) / "SKILL.md").read_bytes(), output / channel)

    (output / "versions.json").write_text(
        json.dumps({"channels": channels, "versions": sorted(versions, reverse=True)}, default=str),
        encoding="utf-8",
    )


if __name__ == "__main__":
    archive(api("releases?per_page=100"), Path("docs/site/public/skills"))
