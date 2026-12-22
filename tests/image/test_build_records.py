"""Tests of the package lock and the checks of a finished live root."""
from pathlib import Path
import hashlib
import importlib.util
import io
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
SOURCE = Path(__file__).resolve().parents[2] / "image/build_records.py"
spec = importlib.util.spec_from_file_location("build_records", SOURCE)
build_records = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_records)


class ScratchTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    def write(self, path: str, text: str = "", mode: int = 0o644) -> Path:
        target = self.scratch / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        target.chmod(mode)
        return target


class LockTest(ScratchTest):
    def setUp(self):
        super().setUp()
        digest = hashlib.sha256(b"package").hexdigest()
        self.write("nano-1-1-x86_64.pkg.tar.zst", "package")
        desc = (f"%FILENAME%\nnano-1-1-x86_64.pkg.tar.zst\n\n%NAME%\nnano\n\n%VERSION%\n1-1\n\n%ARCH%\nx86_64\n\n"
                f"%SHA256SUM%\n{digest}\n\n%LICENSE%\nGPL-3.0-or-later\nother\n\n%DEPENDS%\nncurses\n").encode()
        with tarfile.open(self.scratch / "core.db", "w:gz") as archive:
            entry = tarfile.TarInfo("nano-1-1/desc")
            entry.size = len(desc)
            archive.addfile(entry, io.BytesIO(desc))
        self.index = build_records.read_index(self.scratch / "core.db", "core")

    def lock(self, installed: str) -> list[dict]:
        return build_records.lock_packages(installed, self.index, self.scratch)

    def test_lock(self):
        package, = self.lock("nano 1-1\n")
        self.assertEqual((package["name"], package["version"], package["repository"], package["filename"]),
                         ("nano", "1-1", "core", "nano-1-1-x86_64.pkg.tar.zst"))
        self.assertEqual(package["sha256"], hashlib.sha256(b"package").hexdigest())
        self.assertEqual(package["licenseMetadata"], ["GPL-3.0-or-later", "other"])

    def test_refusals(self):
        for installed, reason in (("vim 1-1\n", "not in the pinned"), ("nano 2-1\n", "pinned snapshot has 1-1"),
                                  ("", "empty")):
            with self.subTest(installed), self.assertRaisesRegex(build_records.RecordError, reason):
                self.lock(installed)
        self.write("nano-1-1-x86_64.pkg.tar.zst", "changed")
        with self.assertRaisesRegex(build_records.RecordError, "does not match"):
            self.lock("nano 1-1\n")


class RootTest(ScratchTest):
    def setUp(self):
        super().setUp()
        self.write("usr/lib/os-release", "NAME=Ferox\nID=ferox\n")
        self.write("etc/hostname", "ferox\n")
        self.write("etc/issue", "Ferox\n")
        self.write("etc/machine-id", "uninitialized\n")
        self.write("etc/shadow", "root:*:14871::::::\ndbus:!*:20000::::::\n")
        self.write("usr/local/bin/ferox-install", mode=0o755)
        self.write("usr/lib/modules/1/vmlinuz")
        self.write("usr/share/ferox/live-only.txt", "/etc/hostname\n/var/lib/ferox/pacman-keyring-ready\n")

    def test_good_root(self):
        self.assertEqual(build_records.check_root(self.scratch), [])

    def test_each_problem_is_reported(self):
        cases = {
            "ID=ferox": lambda: self.write("usr/lib/os-release", "ID=arch\n"),
            "every machine": lambda: self.write("etc/machine-id", "0123\n"),
            "root is not locked": lambda: self.write("etc/shadow", "root::14871::::::\n"),
            "secret shared": lambda: self.write("etc/pacman.d/gnupg/private-keys-v1.d/a.key"),
            "not executable": lambda: self.write("usr/local/bin/ferox-install", mode=0o644),
            "live-only.txt lists": lambda: self.write("usr/share/ferox/live-only.txt", "/missing\n"),
            "sshd.service is enabled": self.enable_sshd,
        }
        for number, (reason, damage) in enumerate(cases.items(), 1):
            damage()
            problems = build_records.check_root(self.scratch)
            self.assertEqual(len(problems), number, problems)
            self.assertTrue(any(reason in problem for problem in problems), problems)

    def enable_sshd(self):
        wants = self.scratch / "etc/systemd/system/multi-user.target.wants"
        wants.mkdir(parents=True)
        (wants / "sshd.service").symlink_to("/usr/lib/systemd/system/sshd.service")


if __name__ == "__main__":
    unittest.main()
