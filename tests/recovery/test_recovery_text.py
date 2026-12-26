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

    def test_restore_boundary_is_not_a_promise_to_restore_every_file(self):
        for path in (RECOVERY, GUIDE):
            with self.subTest(path=path.name):
                text = " ".join(path.read_text().split()).replace("`", "")
                self.assertNotIn("take back everything else", text)
                self.assertIn("boot code on the disk stays", text)
                self.assertIn("GRUB's modules may stay", text)
                self.assertIn("Nested subvolumes are not in the snapshot.", text)
                self.assertIn("Their data stays in the replaced system.", text)

    def test_starting_a_snapshot_has_shared_writable_data(self):
        for path in (RECOVERY, GUIDE):
            with self.subTest(path=path.name):
                text = " ".join(path.read_text().split()).replace("`", "")
                self.assertNotIn("It runs without being changed.", text)
                self.assertIn("Changes to /home and /var/log stay after restart.", text)

    def test_multiple_live_recovery_disks_require_an_explicit_retry(self):
        for path in (RECOVERY, GUIDE):
            with self.subTest(path=path.name):
                text = " ".join(path.read_text().split()).replace("`", "")
                self.assertIn("lists them and stops without restoring", text)
                self.assertIn("Use --disk", text)
                self.assertIn("also to list and preview the intended disk", text)

    def test_it_can_be_read_on_a_plain_console(self):
        text = RECOVERY.read_text()
        self.assertRegex(text, r"^[\n\x20-\x7e]+$")
        self.assertLessEqual(max(map(len, text.splitlines())), 80)
        first = text.splitlines()[:12]
        self.assertTrue(any("does NOT bring back files in /home" in line for line in first))
        self.assertTrue(any("NOT a backup" in line for line in first))


if __name__ == "__main__":
    unittest.main()
