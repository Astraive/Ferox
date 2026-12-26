"""The recovery text, the guide and the test in virtual machines have the same commands.

vm_choices_test.py runs the commands of the text as they are on the medium. A command that is changed in one place alone fails here.
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/installer"))

from vm_choices_test import COMMANDS, TEXT, commands_in  # noqa: E402

RECOVERY = ROOT / "image/profile/airootfs" / TEXT.lstrip("/")
GUIDE = ROOT / "docs/guides/build-and-boot-the-first-image.md"


class RecoveryTextTest(unittest.TestCase):
    def test_the_test_runs_the_commands_of_the_text(self):
        self.assertEqual(commands_in(RECOVERY.read_text()), COMMANDS)

    def test_the_guide_has_no_other_command(self):
        """The guide gives examples. With their names taken out they are the commands of the text."""
        section = GUIDE.read_text().partition("## Restore the system from a snapshot\n")[2]
        lines = [line.partition(" #")[0].strip() for line in section.splitlines() if line.startswith("sudo ferox-restore")]
        self.assertTrue(lines)
        for line in lines:
            general = re.sub(r"(--(?:snapshot|take|delete)) \S+", r"\1 NAME", line)
            general = re.sub(r"--disk \S+", "--disk DISK", re.sub(r'--reason ".*"', '--reason "REASON"', general))
            self.assertIn(general, COMMANDS, line)

    def test_live_medium_recovery_does_not_claim_cross_version_compatibility(self):
        # The VM cases install and recover with the same image; other versions were not tested.
        for path in (RECOVERY, GUIDE):
            with self.subTest(path=path.name):
                text = " ".join(path.read_text().split())
                self.assertIn("Use the Ferox ISO from the installation.", text)
                self.assertIn("Recovery with other image versions has not been tested.", text)
                self.assertNotIn("Any version will do", text)

    def test_it_can_be_read_on_a_plain_console(self):
        text = RECOVERY.read_text()
        self.assertRegex(text, r"^[\n\x20-\x7e]+$")
        self.assertLessEqual(max(map(len, text.splitlines())), 80)
        first = text.splitlines()[:12]
        self.assertTrue(any("does NOT bring back files in /home" in line for line in first))
        self.assertTrue(any("NOT a backup" in line for line in first))


if __name__ == "__main__":
    unittest.main()
