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
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.workspace import discard, load  # noqa: E402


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

    def refused(self, *reasons: str, output: Path | None = None, name: str = "work", options: tuple[str, ...] = ()) -> None:
        """An offline build with an empty cache can get no further than to its first input."""
        output, work = output or self.directory / "output", self.directory / name
        run = subprocess.run([self.directory / "repository/scripts/build-iso.sh", "--output", output, "--work", work,
                              "--offline", *options], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 1, run.stderr)
        for reason in reasons:
            self.assertIn(reason, run.stderr)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.directory.glob(".output.part-*")), [])
        jobs = list(work.glob("job-*"))
        self.assertEqual([list(load(job).completed) for job in jobs], [[]] if "--resume" in options else [])
        self.planned = (work / "cache").exists()

    def test_without_inputs(self):
        self.refused("/snapshot/indexes/0: unavailable-catalog: core.db", "/snapshot/indexes/1")
        self.assertTrue(self.planned)

    def test_a_path_with_the_names_of_stages_skips_none(self):
        for options in ((), ("--resume",)):
            self.refused("unavailable-catalog: core.db", name="a inputs prepare build z", options=options)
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

    def test_overlapping_directories_stop_before_the_first_file(self):
        self.refused("overlapping-paths", output=self.directory / "work/output")
        self.assertFalse((self.directory / "work").exists())

    def mount(self, *what) -> None:
        (self.directory / "work").mkdir()
        subprocess.run(["mount", *what, self.directory / "work"], check=True)
        self.addCleanup(subprocess.run, ["umount", self.directory / "work"], check=True)

    def test_a_small_disk_stops_before_the_acquisition(self):
        self.mount("-t", "tmpfs", "-o", "size=256m", "tmpfs")
        for options in ((), ("--resume",)):
            self.refused("insufficient-space", options=options)
            self.assertFalse(self.planned)

    def test_a_mount_in_unfinished_work_is_not_deleted_through(self):
        outside, place = self.directory / "outside", self.directory / "w\u00f6rk dir/root/m"
        outside.mkdir()
        (outside / "file").touch()
        place.mkdir(parents=True)
        subprocess.run(["mount", "--bind", outside, place], check=True)
        try:
            with self.assertRaisesRegex(Refusal, "still-mounted"):
                discard(place.parents[1], ["root"])
        finally:
            subprocess.run(["umount", place], check=True)
        self.assertTrue((outside / "file").exists())
        discard(place.parents[1], ["root"])
        self.assertFalse(place.parent.exists())

    def test_a_file_system_without_links_or_owners_stops_before_the_acquisition(self):
        disk = self.directory / "disk.img"
        with disk.open("wb") as file:
            file.truncate(40 << 30)  # sparse: large enough for a build, if it were another file system
        subprocess.run(["mkfs.fat", "-F", "32", disk], check=True, stdout=subprocess.DEVNULL)
        self.mount("-o", "loop", disk)
        self.refused("symbolicLinks: missing-property", "hardLinks", "ownership", "modes", "capabilities", "caseSensitiveNames")
        self.assertFalse(self.planned)


if __name__ == "__main__":
    unittest.main()
