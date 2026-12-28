# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Populate a fresh VitePress build with a HEAD preview and published CLI skills."""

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

    latest = "\n".join(
        f'<li>Latest {channel.title()}: <a href="{channel}/SKILL.md">{channels[channel]} SKILL.md</a></li>'
        for channel in ("stable", "beta")
        if channel in channels
    )
    releases_html = "\n".join(
        f'<li><a href="{version}/SKILL.md">{version} SKILL.md</a></li>' for version in sorted(versions, reverse=True)
    )
    (output / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>memu-cli SKILL.md archive</title>
<style>body {{ max-width: 42rem; margin: 3rem auto; padding: 0 1rem; font: 1rem/1.7 system-ui }}</style>
<main>
<h1>memu-cli SKILL.md archive</h1>
<p>For installation, use <a href="https://memu.pro/SKILL.md">memu.pro/SKILL.md</a>.</p>
<ul>
{latest}
<li><a href="main/SKILL.md">main SKILL.md</a> — development preview only</li>
</ul>
<h2>All published versions</h2>
<p>These links pin the original instructions. The commands may install a newer package.</p>
<ul>
{releases_html}
</ul>
</main>
</html>
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    archive(api("releases?per_page=100"), Path("docs/.vitepress/dist/skills"))
