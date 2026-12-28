# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Populate a fresh VitePress build from published CLI releases, never from HEAD."""

import subprocess
from pathlib import Path
from typing import Any

from release_cli import PREFIX, api, published_versions, valid_release


def archive(releases: list[dict[str, Any]], output: Path) -> None:
    channels = {}
    for version, release in published_versions(releases):
        tag = release["tag_name"]
        if not valid_release(tag.removeprefix(PREFIX), version):
            continue
        data = subprocess.check_output(["git", "cat-file", "blob", f"refs/tags/{tag}:SKILL.md"])  # noqa: S603, S607
        path = output / str(version) / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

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
