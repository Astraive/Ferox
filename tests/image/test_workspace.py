"""Edges of a build's directories that the evidence cases do not show."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import contents, workspace  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

# As the kernel writes it: a blank as \040, every letter as its own bytes, and a name that is no UTF-8.
TABLE = "".join(f"{number} 1 0:5 / {place} rw,relatime - tmpfs none rw\n" for number, place in enumerate((
    "/", "/tmp/with\\040blank/root/proc", "/tmp/w\u00f6rk/root/m", "/tmp/back\\134slash", "/tmp/cr\rx/root/m"), 20)).encode() \
    + b"30 1 0:5 / /tmp/bad\xff/m rw - tmpfs none rw\n"


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_mount_is_found_below_any_path(self):
        table = self.directory / "mountinfo"
        table.write_bytes(TABLE)
        for path in ("/tmp/with blank/root", "/tmp/w\u00f6rk/root", "/tmp/w\u00f6rk/root/m", "/tmp/back\\slash", "/tmp/cr\rx/root",
                     os.fsdecode(b"/tmp/bad\xff")):
            self.assertTrue(workspace.mounted(Path(path), table), path)
        for path in ("/tmp/with", "/tmp/w\u00f6rk/roo", "/tmp/work"):
            self.assertFalse(workspace.mounted(Path(path), table), path)

    def test_a_whole_stage_needs_no_more_space(self):
        lock = decode((ROOT / "image/inputs.lock.json").read_bytes())
        working = [set(workspace.worksheet(lock, completed=list(workspace.STAGES)[:count])["working"]) for count in range(4)]
        self.assertEqual([len(rows) for rows in working], [8, 7, 6, 0])
        self.assertEqual(working[0] - working[2], {"inputs still to fetch", "build system"})
        # A disk that is too small for a whole build can still be large enough for the rest of one.
        fresh, rest = (workspace.worksheet(lock, completed=done) for done in ((), ("inputs", "prepare")))
        free = sum(rest["working"].values()) + rest["retained"]["result"]
        workspace.check_capacity(rest, self.directory, self.directory, lambda path: (1, free))
        with self.assertRaisesRegex(Refusal, "insufficient-space"):
            workspace.check_capacity(fresh, self.directory, self.directory, lambda path: (1, free))

    def test_the_compared_root_is_the_one_on_the_medium(self):
        packed = self.directory / "airootfs.sfs"
        packed.write_bytes(b"root")
        described = {"root": {"packing": {"digest": contents.file_digest(packed)}}}
        contents.check_unpacked(described, packed)
        packed.write_bytes(b"other")
        with self.assertRaisesRegex(Refusal, "other-root"):
            contents.check_unpacked(described, packed)


if __name__ == "__main__":
    unittest.main()
