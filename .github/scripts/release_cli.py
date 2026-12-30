# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging==26.0"]
# ///
"""Manual memu-cli publication. Retry failed jobs to reuse the original artifact."""

import hashlib
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen

from packaging.version import InvalidVersion, Version

PREFIX = "memu-cli-v"


def valid_release(raw: str, version: Version) -> bool:
    return (
        str(version) == raw
        and not (version.is_devrelease or version.local or version.epoch)
        and len(version.release) == 3
    )


def validate(raw: str) -> Version:
    try:
        version = Version(raw)
    except InvalidVersion:
        sys.exit("Invalid memu-cli version")
    if not valid_release(raw, version):
        sys.exit("Expected a canonical public X.Y.Z release, e.g. 0.11.0b5 or 0.11.0")
    return version


def stamp(version: Version) -> None:
    path = Path("pyproject.toml")
    text = path.read_text(encoding="utf-8")
    project = tomllib.loads(text)["project"]
    text = text.replace(f'version = "{project["version"]}"', f'version = "{version}"', 1)
    if project["name"] != "memu-cli" or tomllib.loads(text)["project"]["version"] != str(version):
        sys.exit("Could not stamp memu-cli version")
    path.write_text(text, encoding="utf-8")


def distributions(version: Version) -> dict[str, str]:
    files = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path("dist").iterdir() if p.name != ".gitignore"
    }
    if files.keys() != {f"memu_cli-{version}-py3-none-any.whl", f"memu_cli-{version}.tar.gz"}:
        sys.exit(f"Unexpected distributions: {list(files)}")
    return files


def prepare_upload(version: Version, files: dict[str, str]) -> bool:
    try:
        with urlopen(f"https://pypi.org/pypi/memu-cli/{version}/json", timeout=30) as response:
            urls = json.load(response)["urls"]
    except HTTPError as error:
        if error.code == 404:
            return True
        raise
    published = {item["filename"]: item["digests"]["sha256"] for item in urls}
    if not published.items() <= files.items():
        sys.exit("PyPI files do not match this build; retry failed jobs with the original artifact")
    # Only prune the publish job's copy. Retries download the original pair again.
    for name in published:
        (Path("dist") / name).unlink()
    return published != files


def gh(*args: str) -> str:
    return subprocess.check_output(["gh", *args], text=True)  # noqa: S603, S607


def api(route: str) -> list[dict[str, Any]]:
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{{owner}}/{{repo}}/{route}"))
    return [item for page in pages for item in page]


def published_versions(releases: list[dict[str, Any]]) -> Iterator[tuple[Version, dict[str, Any]]]:
    for release in releases:
        tag = release["tag_name"]
        if release["draft"] or not tag.startswith(PREFIX):
            continue
        try:
            yield Version(tag.removeprefix(PREFIX)), release
        except InvalidVersion:
            continue


def latest(version: Version, releases: list[dict[str, Any]]) -> bool:
    return not version.is_prerelease and not any(
        other > version and not other.is_prerelease and not release["prerelease"]
        for other, release in published_versions(releases)
    )


def release_notes(version: Version, releases: list[dict[str, Any]]) -> list[str]:
    notes = ["--notes", f"https://pypi.org/project/memu-cli/{version}/"]
    # Backfills can arrive out of order. Never let GitHub infer a baseline from another release line.
    previous = max(
        (
            other
            for other, release in published_versions(releases)
            if other < version
            and valid_release(release["tag_name"].removeprefix(PREFIX), other)
            and (version.is_prerelease or not (other.is_prerelease or release["prerelease"]))
        ),
        default=None,
    )
    if previous is not None:
        notes.extend(["--generate-notes", "--notes-start-tag", f"{PREFIX}{previous}"])
    return notes


def check_tag(tag: str, sha: str) -> bool:
    refs = api(f"git/matching-refs/tags/{tag}")
    ref = next((r for r in refs if r["ref"] == f"refs/tags/{tag}"), None)
    if not ref:
        return False
    target = ref["object"]
    while target["type"] == "tag":
        target = json.loads(gh("api", f"repos/{{owner}}/{{repo}}/git/tags/{target['sha']}"))["object"]
    if target["sha"] != sha:
        sys.exit(f"{tag} does not point to {sha}")
    return True


def missing_assets(files: dict[str, str], assets: list[dict[str, Any]]) -> dict[str, str]:
    missing = files.copy()
    for asset in assets:
        name = asset["name"]
        if name not in missing or asset.get("digest") != f"sha256:{missing.pop(name)}":
            sys.exit(f"Conflicting or unverifiable GitHub asset: {name}")
    return missing


def github(version: Version, files: dict[str, str], *, publish: bool) -> None:
    tag = f"{PREFIX}{version}"
    sha = os.environ["GITHUB_SHA"]
    tagged = check_tag(tag, sha)

    releases = api("releases?per_page=100")
    release = next((r for r in releases if r["tag_name"] == tag), None)
    missing = missing_assets(files, release["assets"]) if release else files
    if release and not release["draft"]:
        if not tagged or missing or release["prerelease"] != version.is_prerelease:
            sys.exit(f"Conflicting or incomplete public release for {tag}")
        return
    if release and release["target_commitish"] != sha:
        sys.exit(f"Cannot verify draft target for {tag}")

    prerelease = f"--prerelease={str(version.is_prerelease).lower()}"
    if not publish:
        paths = [f"dist/{name}" for name in missing]
        if not release:
            gh(
                "release",
                "create",
                tag,
                *paths,
                "--draft",
                "--target",
                sha,
                "--title",
                f"memu-cli {version}",
                *release_notes(version, releases),
                prerelease,
            )
        elif paths:
            gh("release", "upload", tag, *paths)
        return

    if not release or missing:
        sys.exit(f"Missing or incomplete draft for {tag}")
    # Create-only: a concurrent tag creation must fail, not silently change the release target.
    if not tagged:
        gh("api", "repos/{owner}/{repo}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}")
    gh("release", "edit", tag, "--draft=false", prerelease, f"--latest={str(latest(version, releases)).lower()}")


if __name__ == "__main__":
    command = sys.argv[1]
    requested = validate(os.environ["MEMU_CLI_VERSION"])
    if command == "stamp":
        stamp(requested)
    elif command == "check":
        upload = prepare_upload(requested, distributions(requested))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(f"upload={str(upload).lower()}", file=output)
    elif command in {"draft", "release"}:
        github(requested, distributions(requested), publish=command == "release")
    else:
        sys.exit("Expected stamp, draft, check or release")
