"""Offline: uv run --no-project --with packaging .github/scripts/test_archive_skills.py"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from archive_skills import archive, write_skill


class ArchiveTest(unittest.TestCase):
    def test_templates_follow_each_release(self) -> None:
        source = Path("SKILL.md").read_bytes().replace(b"\r\n", b"\n")
        expected = (
            source
            .replace(b"<!-- skill_install_command -->\n", b"")
            .replace(b"pip install --upgrade memu-cli", b"{{skill_install_command}}")
            .replace(b"<!-- skill_configuring_staging -->", b"{{skill_configuring_staging}}")
        )
        releases = [
            {"tag_name": "memu-cli-v1.0.0", "draft": False, "prerelease": False},
            {"tag_name": "memu-cli-v1.1.0b1", "draft": False, "prerelease": True},
        ]
        with TemporaryDirectory() as tmp, patch("archive_skills.subprocess.check_output") as read:
            output = Path(tmp)
            read.side_effect = [source, source + b"stable", source + b"beta"]
            archive(releases, output)
            for name, suffix in [
                ("main", b""),
                ("stable", b"stable"),
                ("1.0.0", b"stable"),
                ("beta", b"beta"),
                ("1.1.0b1", b"beta"),
            ]:
                self.assertEqual((output / name / "SKILL.md").read_bytes(), source + suffix)
                self.assertEqual((output / name / "SKILL.template.md").read_bytes(), expected + suffix)
            write_skill(b"legacy\r\n", output / "stable")
            self.assertFalse((output / "stable/SKILL.template.md").exists())
            with self.assertRaises(ValueError):
                write_skill(source + source, output)


if __name__ == "__main__":
    unittest.main()
