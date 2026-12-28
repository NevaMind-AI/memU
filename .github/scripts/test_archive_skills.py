"""Offline: uv run --no-project --with packaging .github/scripts/test_archive_skills.py"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from archive_skills import archive


class ArchiveTest(unittest.TestCase):
    def test_preview_is_not_a_release_fallback(self) -> None:
        with TemporaryDirectory() as tmp, patch("archive_skills.subprocess.check_output", return_value=b"preview"):
            root = Path(tmp)
            archive([], root)
            self.assertEqual(list(root.iterdir()), [root / "main"])

    def test_release_channels_and_raw_bytes(self) -> None:
        releases = [
            {"tag_name": "memu-cli-v0.11.0b10", "draft": False, "prerelease": True},
            {"tag_name": "memu-cli-v0.11.0b9", "draft": False, "prerelease": True},
            {"tag_name": "memu-cli-v0.11.0rc1", "draft": False, "prerelease": True},
            {"tag_name": "memu-cli-v0.10.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v0.9.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v0.11.0", "draft": True, "prerelease": False},
            {"tag_name": "v1.5.1", "draft": False, "prerelease": False},
        ]
        with TemporaryDirectory() as tmp, patch("archive_skills.subprocess.check_output") as git:
            git.side_effect = lambda args: args[-1].encode() + b"\r\n"
            root = Path(tmp)
            archive(releases, root)
            self.assertEqual(git.call_count, 6)
            self.assertEqual((root / "main/SKILL.md").read_bytes(), b"HEAD:SKILL.md\r\n")
            self.assertTrue((root / "0.11.0rc1/SKILL.md").is_file())
            for alias, version in (("stable", "0.10.0"), ("beta", "0.11.0b10")):
                expected = f"refs/tags/memu-cli-v{version}:SKILL.md\r\n".encode()
                for name in (version, alias):
                    self.assertEqual((root / name / "SKILL.md").read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
