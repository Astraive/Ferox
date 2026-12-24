"""The separate check notices each kind of loss, on small disk images.

    sudo python3 -B -m unittest discover -s tests/recovery -v
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/installer"))

from disk_contents import attached, blank, command, mounted, partitions, write  # noqa: E402

CHECK = ROOT / "tests/recovery/preserve_check.py"
RUN = {"schemaVersion": "1.0", "criterionId": "RUN", "source": {"revision": "0" * 40}, "procedure": {"id": "x", "revision": "0" * 64},
       "subject": {"kind": "fixture", "identity": "made-up.img", "sha256": "0" * 64},
       "target": {"id": "loop-devices", "modality": "synthetic", "configuration": "Two small disk images; nothing was started"},
       "observation": {"evidencePointer": "this test", "verdict": "Pass"}}


@unittest.skipUnless(os.geteuid() == 0, "needs root for loop devices")
class PreserveCheckTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.disk, self.other = self.work / "disk.img", self.work / "other.img"
        blank(self.disk)
        with attached(self.disk) as disk:
            root = partitions(disk, "label: gpt\nsize=1MiB\nsize=1MiB\nsize=2GiB\n")[2]
            command("mkfs.btrfs", "--quiet", "--label", "ferox", root)
            with mounted(root) as top:
                for name in ("@", "@home", "@log"):
                    command("btrfs", "subvolume", "create", str(top / name))
                write(top, "@home/anna/letter", "dear\n")
                write(top, "@home/anna/.bash_history", "ls\n")
                (top / "@home/anna/link").symlink_to("letter")
                os.setxattr(top / "@home/anna/letter", "user.comment", b"mine")
                write(top, "@log/seed/old.log", "line\n")
                write(top, "@/etc/issue", "Ferox\n")
        with self.other.open("wb") as image:
            image.truncate(256 * 1024 ** 2)
        command("mkfs.btrfs", "--quiet", "--label", "ferox", str(self.other))
        with attached(self.other) as disk, mounted(disk) as top:
            write(top, "photo", "pixels\n")
        (self.work / "run.json").write_text(json.dumps(RUN))
        self.check("record", "--out", self.work / "before.json")

    def check(self, action, *options):
        return subprocess.run([sys.executable, "-B", CHECK, action, "--disk", self.disk, "--other", self.other, *options],
                              capture_output=True, text=True)

    def compare(self):
        result = self.check("compare", "--before", self.work / "before.json", "--run", self.work / "run.json", "--out", self.work)
        receipt = self.work / "preserve-user-data-receipt.json"
        valid = subprocess.run([sys.executable, "-B", ROOT / "scripts/validate-verification-receipt.py", receipt], capture_output=True, text=True)
        self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)
        verdict = json.loads(receipt.read_text())["observation"]["verdict"]
        self.assertEqual(verdict, "Fail" if result.returncode else "Pass", result.stderr)
        return result.stdout.splitlines()[1:]

    def change(self, act, disk=None):
        with attached(disk or self.disk) as device:
            subprocess.run(["partx", "--update", device], capture_output=True)
            with mounted(device if disk else f"{device}p3") as top:
                act(top)

    def test_nothing_is_reported_when_only_the_system_changed(self):
        self.change(lambda top: (write(top, "@/etc/issue", "other\n"), write(top, "@home/anna/.bash_history", "ls\npwd\n"),
                                 write(top, "@log/journal/system", "new\n")))
        self.assertEqual(self.compare(), [""])

    def test_each_loss_is_reported(self):
        def keep_time(path, act):
            times = path.stat()
            act(path)
            os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))

        letter = "@home/anna/letter"
        cases = (
            ("one byte", lambda top: keep_time(top / letter, lambda path: path.write_text("deaR\n")), "home: anna/letter: another sha256"),
            ("mode", lambda top: (top / letter).chmod(0o600), "home: anna/letter: another mode"),
            ("owner", lambda top: os.chown(top / letter, 5, -1), "home: anna/letter: another owner"),
            ("attribute", lambda top: os.setxattr(top / letter, "user.comment", b"yours"), "home: anna/letter: another attributes"),
            ("lost", lambda top: (top / "@log/seed/old.log").unlink(), "log: seed/old.log: lost"))
        for name, act, wanted in cases:
            with self.subTest(name):
                self.check("record", "--out", self.work / "before.json")
                self.change(act)
                self.assertIn(wanted, self.compare())
        self.check("record", "--out", self.work / "before.json")
        self.change(lambda top: (top / "photo").unlink(), self.other)
        self.assertIn("other disk: photo: lost", self.compare())


if __name__ == "__main__":
    unittest.main()
