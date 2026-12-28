# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Stage raw CLI skills and their version index for VitePress."""

import json
import subprocess
from pathlib import Path
from typing import Any

from release_cli import PREFIX, api, published_versions, valid_release


def copy_skill(ref: str, directory: Path) -> None:
    data = subprocess.check_output(["git", "cat-file", "blob", f"{ref}:SKILL.md"])  # noqa: S603, S607
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_bytes(data)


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
        (output / channel).mkdir(exist_ok=True)
        (output / channel / "SKILL.md").write_bytes((output / str(version) / "SKILL.md").read_bytes())

    (output / "versions.json").write_text(
        json.dumps({"channels": channels, "versions": sorted(versions, reverse=True)}, default=str),
        encoding="utf-8",
    )


if __name__ == "__main__":
    archive(api("releases?per_page=100"), Path("docs/site/public/skills"))
