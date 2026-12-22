"""What stops scripts/build-iso.sh before it has any input. Needs root, as the script does, but no network.

The image workflow also stops builds that have all inputs, and compares two whole ones.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(os.geteuid() == 0, "needs root")
class EarlyStopTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("image", "scripts"):
            shutil.copytree(ROOT / name, self.directory / "repository" / name, symlinks=True)

    def change(self, path: str, old: str, new: str) -> None:
        file = self.directory / "repository" / path
        text = file.read_text()
        self.assertIn(old, text)
        file.write_text(text.replace(old, new))

    def refused(self, *reasons: str) -> None:
        """An offline build with an empty cache can get no further than to its first input."""
        output, work = self.directory / "output", self.directory / "work"
        run = subprocess.run([self.directory / "repository/scripts/build-iso.sh", "--output", output, "--work", work,
                              "--offline"], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 1, run.stderr)
        for reason in reasons:
            self.assertIn(reason, run.stderr)
        self.assertEqual(list(output.iterdir()), [])
        self.assertEqual(list(work.glob("run.*")), [])
        self.planned = (work / "cache").exists()

    def test_without_inputs(self):
        self.refused("/snapshot/indexes/0: unavailable-catalog: core.db", "/snapshot/indexes/1")
        self.assertTrue(self.planned)

    def test_an_undeclared_architecture_name_stops_before_the_acquisition(self):
        self.change("image/profile/profiledef.sh", 'arch="x86_64"', 'arch="x64"')
        self.refused("unknown-architecture: 'x64' is not declared")
        self.assertFalse(self.planned)

    def test_a_target_out_of_scope_stops_before_the_acquisition(self):
        self.change("image/profile/profiledef.sh", "'uefi.systemd-boot'", "'uefi-secure-boot.systemd-boot'")
        self.refused("out-of-scope")
        self.assertFalse(self.planned)

    def test_another_recipe_than_the_locked_one_stops_before_the_acquisition(self):
        self.change("image/chroot-build.sh", "pacman-key --init", "pacman-key --init || true")
        self.refused("image/chroot-build.sh is not the one that the input lock names for prepare")
        self.assertFalse(self.planned)


if __name__ == "__main__":
    unittest.main()
