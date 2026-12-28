# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Populate a fresh VitePress build with a HEAD preview and published CLI skills."""

import subprocess
from pathlib import Path
from typing import Any

from packaging.version import Version
from release_cli import PREFIX, api, published_versions, valid_release


def copy_skill(ref: str, directory: Path) -> None:
    data = subprocess.check_output(["git", "cat-file", "blob", f"{ref}:SKILL.md"])  # noqa: S603, S607
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_bytes(data)


def archive(releases: list[dict[str, Any]], output: Path) -> None:
    copy_skill("HEAD", output / "main")
    channels: dict[str, Version] = {}
    for version, release in published_versions(releases):
        tag = release["tag_name"]
        if not valid_release(tag.removeprefix(PREFIX), version):
            continue
        copy_skill(f"refs/tags/{tag}", output / str(version))

        if not version.is_prerelease and not release["prerelease"]:
            channel = "stable"
        elif version.pre and version.pre[0] == "b" and release["prerelease"]:
            channel = "beta"
        else:
            continue
        if channel not in channels or version > channels[channel]:
            channels[channel] = version

    for channel, version in channels.items():
        (output / channel).mkdir(exist_ok=True)
        (output / channel / "SKILL.md").write_bytes((output / str(version) / "SKILL.md").read_bytes())


if __name__ == "__main__":
    archive(api("releases?per_page=100"), Path("docs/.vitepress/dist/skills"))
