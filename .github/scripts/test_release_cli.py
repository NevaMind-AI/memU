"""Offline: uv run --no-project --with packaging .github/scripts/test_release_cli.py"""

import io
import unittest
from unittest.mock import patch

import release_cli as cli


class ReleaseTest(unittest.TestCase):
    def test_versions(self) -> None:
        for raw in ("bad", "0.11.0b5.dev0", "0.11.0+local", "v0.11.0", "1.2.3\n"):
            with self.assertRaises(SystemExit):
                cli.validate(raw)
        releases = [
            {"tag_name": "v9.0.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v0.10.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v1.0.0", "draft": True, "prerelease": False},
        ]
        self.assertFalse(cli.latest(cli.validate("0.9.0"), releases))
        self.assertFalse(cli.latest(cli.validate("0.11.0b5"), releases))
        self.assertTrue(cli.latest(cli.validate("0.11.0"), releases))

    def test_release_notes(self) -> None:
        releases = [
            {"tag_name": "v0.11.0b9", "draft": False},
            {"tag_name": "memu-cli-v0.11.0b8", "draft": True},
            {"tag_name": "memu-cli-vinvalid", "draft": False},
            {"tag_name": "memu-cli-v0.11.0rc1.dev0", "draft": False},
            {"tag_name": "memu-cli-v0.11.0", "draft": False},
            {"tag_name": "memu-cli-v0.12.0", "draft": False},
        ]
        version = cli.validate("0.11.0")
        link = ["--notes", "https://pypi.org/project/memu-cli/0.11.0/"]
        releases.append({"tag_name": "memu-cli-v0.11.0b7", "draft": False, "prerelease": True})
        self.assertEqual(cli.release_notes(version, releases), link)
        releases.extend([
            {"tag_name": "memu-cli-v0.10.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v0.10.1", "draft": False, "prerelease": True},
            {"tag_name": "memu-cli-v0.9.0", "draft": False, "prerelease": False},
        ])
        self.assertEqual(
            cli.release_notes(version, releases), [*link, "--generate-notes", "--notes-start-tag", "memu-cli-v0.10.0"]
        )
        self.assertEqual(cli.release_notes(cli.validate("0.11.0b9"), releases)[-1], "memu-cli-v0.11.0b7")
        self.assertEqual(cli.release_notes(cli.validate("0.12.0a1"), releases)[-1], "memu-cli-v0.11.0")

    def test_partial_pypi(self) -> None:
        version = cli.validate("0.11.0")
        data = b'{"urls":[{"filename":"wheel","digests":{"sha256":"abc"}}]}'
        files = {"wheel": "abc", "sdist": "def"}
        with patch.object(cli.Path, "unlink", autospec=True) as unlink, patch.object(cli, "urlopen") as fetch:
            fetch.side_effect = cli.HTTPError("url", 404, "not found", {}, None)
            self.assertTrue(cli.prepare_upload(version, files))
            unlink.assert_not_called()
            fetch.side_effect = lambda *a, **kw: io.BytesIO(data)
            self.assertTrue(cli.prepare_upload(version, files))
            unlink.assert_called_once_with(cli.Path("dist/wheel"))
            self.assertFalse(cli.prepare_upload(version, {"wheel": "abc"}))
            with self.assertRaises(SystemExit):
                cli.prepare_upload(version, {"wheel": "different"})

    def test_github_retry(self) -> None:
        version = cli.validate("0.11.0b5")
        tag = f"memu-cli-v{version}"
        files = {"wheel": "abc", "sdist": "def"}
        ref = {"ref": f"refs/tags/{tag}", "object": {"type": "commit", "sha": "built"}}
        asset = {"name": "wheel", "digest": "sha256:abc"}
        draft = {"tag_name": tag, "draft": True, "target_commitish": "built", "assets": [asset]}
        with (
            patch.dict(cli.os.environ, GITHUB_SHA="built"),
            patch.object(cli, "gh") as gh,
            patch.object(cli, "api") as api,
            patch.object(cli, "urlopen", side_effect=AssertionError("no PyPI lookup")),
        ):
            api.return_value = []
            cli.github(version, files, publish=False)
            self.assertEqual(gh.call_count, 1)
            self.assertIn("--draft", gh.call_args.args)
            self.assertIn("--target", gh.call_args.args)
            self.assertIn("built", gh.call_args.args)
            self.assertIn("--prerelease=true", gh.call_args.args)
            self.assertIn("https://pypi.org/project/memu-cli/0.11.0b5/", gh.call_args.args)
            self.assertNotIn("--generate-notes", gh.call_args.args)
            refs = []
            api.side_effect = lambda route: refs if route.startswith("git/") else [draft]
            gh.reset_mock()
            with self.assertRaises(SystemExit):
                cli.github(version, files, publish=True)
            cli.github(version, files, publish=False)
            gh.assert_called_once_with("release", "upload", tag, "dist/sdist")
            draft["assets"].append({"name": "sdist", "digest": "sha256:def"})
            gh.reset_mock()
            cli.github(version, files, publish=False)
            gh.assert_not_called()
            cli.github(version, files, publish=True)
            self.assertIn("sha=built", gh.call_args_list[0].args)
            self.assertIn("--latest=false", gh.call_args.args)
            self.assertIn("--prerelease=true", gh.call_args.args)
            self.assertIn("--draft=false", gh.call_args.args)
            self.assertNotIn("--notes", gh.call_args.args)
            self.assertNotIn("--generate-notes", gh.call_args.args)
            gh.reset_mock()
            refs.append(ref)
            draft.update(draft=False, prerelease=True)
            cli.github(version, files, publish=True)
            asset["digest"] = "sha256:wrong"
            with self.assertRaises(SystemExit):
                cli.github(version, files, publish=True)
            with patch.dict(cli.os.environ, GITHUB_SHA="different"), self.assertRaises(SystemExit):
                cli.github(version, files, publish=True)
            gh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
