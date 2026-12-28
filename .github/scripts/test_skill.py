"""Check the raw CLI skill consumed by Dashboard's adaptArchivedSkill."""

import re
import subprocess
import unittest

INSTALL = "<!-- skill_install_command -->"
STAGING = "<!-- skill_configuring_staging -->"


class SkillTest(unittest.TestCase):
    def check_skill(self, markdown: str) -> None:
        # JavaScript measures string length in UTF-16 code units.
        self.assertLessEqual(len(markdown.encode("utf-16-le")) // 2, 64_000)
        self.assertTrue(markdown.startswith("---\nname: install-memu\n"), "Expected install-memu frontmatter (LF)")
        self.assertNotIn("{{", markdown, "SKILL.md must work without template substitution")
        for marker in (INSTALL, STAGING):
            self.assertEqual(markdown.count(marker), 1, f"Expected exactly one {marker}")
            self.assertIn(marker, markdown.split("\n"), f"Keep {marker} on its own line")

        before = markdown.partition(STAGING)[0]
        block = re.search(rf"{INSTALL}\n```sh\n([^`\r\n]+)\n```$", before, re.MULTILINE)
        self.assertTrue(block and block[1].strip(), f"Expected a single-line sh install block before {STAGING}")
        self.assertNotRegex(
            before,
            r"(?:<your-binary>|\bmemu-[\w-]+)\s+(?:docs\s+install|init|install)\b",
            f"Place {STAGING} before the first host docs install, init or install",
        )

    def test_root_skill(self) -> None:
        # Match archive_skills.py byte for byte, regardless of checkout newline settings.
        data = subprocess.check_output(["git", "cat-file", "blob", "HEAD:SKILL.md"])  # noqa: S607
        self.check_skill(data.decode("utf-8"))

    def test_invalid_edits(self) -> None:
        prefix = f"---\nname: install-memu\n---\n{INSTALL}\n```sh\npip install memu-cli\n```\n"
        skill = f"{prefix}{STAGING}\n`<your-binary> docs install`\n"
        self.check_skill(skill)
        for invalid in (
            skill.replace("install-memu", "other"),
            skill + "😀" * 32_000,
            skill + "{{placeholder}}",
            skill + INSTALL,
            skill.replace(STAGING, ""),
            skill.replace("```sh", "```bash"),
            skill.replace("pip install", "pip\ninstall"),
            skill.replace(STAGING, "").replace(INSTALL, f"{STAGING}\n{INSTALL}"),
            skill.replace(STAGING, "") + STAGING,
            skill.replace(STAGING, f"`<your-binary> init`\n{STAGING}"),
            skill.replace(STAGING, f"`<your-binary> install --non-interactive`\n{STAGING}"),
        ):
            with self.subTest(edit=invalid[:180]), self.assertRaises(AssertionError):
                self.check_skill(invalid)


if __name__ == "__main__":
    unittest.main()
