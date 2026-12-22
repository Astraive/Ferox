"""Ferox's identity against real pacman: first install, package upgrade, reinstall.

Arch packages are not needed. Two tiny stand-ins for Arch's "filesystem" package are built
here, and pacman installs them over the profile's own overlay in a scratch root, the way
mkarchiso does. Needs root (for pacman and its chroot) and pacman.
"""
from pathlib import Path
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

OVERLAY = Path(__file__).resolve().parents[2] / "image/profile/airootfs"
ARCH = 'NAME="Arch Linux"\nID=arch\nBUILD_ID=rolling\n# {version}\n'


def missing() -> str:
    if os.geteuid() != 0:
        return "needs root"
    if not shutil.which("pacman"):
        return "needs pacman"
    return ""


@unittest.skipIf(missing(), missing())
class IdentityUpgradeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="ferox-identity-")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.root = self.scratch / "root"
        shutil.copytree(OVERLAY, self.root, symlinks=True)
        (self.root / "var/lib/pacman").mkdir(parents=True)
        # pacman runs hooks chrooted into the new root, so that needs the one program they use.
        install = shutil.which("install")
        libraries = re.findall(r"(/\S+) \(0x", subprocess.run(["ldd", install], capture_output=True, text=True,
                                                              check=True).stdout)
        for source, target in [(install, "/usr/bin/install"), *((path, path) for path in libraries)]:
            destination = self.root / target.lstrip("/")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, destination)
        self.config = self.scratch / "pacman.conf"
        self.config.write_text("[options]\nArchitecture = x86_64\nSigLevel = Never\nLocalFileSigLevel = Never\n")
        self.pacman("-U", self.package("coreutils", "1-1", {}))  # the hooks depend on it by name

    def package(self, name: str, version: str, files: dict, backup=()) -> Path:
        """Write a minimal pacman package. A str is a file, a Path is a symlink target."""
        info = [f"pkgname = {name}", f"pkgver = {version}", "pkgdesc = stand-in", "arch = any", "size = 1"]
        info += [f"backup = {path}" for path in backup]
        target = self.scratch / f"{name}-{version}-any.pkg.tar"
        with tarfile.open(target, "w") as archive:
            for path, content in {".PKGINFO": "\n".join(info) + "\n", **files}.items():
                for parent in reversed(Path(path).parents[:-1]):
                    entry = tarfile.TarInfo(f"{parent}/")
                    entry.type, entry.mode = tarfile.DIRTYPE, 0o755
                    archive.addfile(entry)
                entry = tarfile.TarInfo(path)
                if isinstance(content, Path):
                    entry.type, entry.linkname = tarfile.SYMTYPE, str(content)
                    archive.addfile(entry)
                else:
                    data = content.encode()
                    entry.size, entry.mode = len(data), 0o644
                    archive.addfile(entry, io.BytesIO(data))
        return target

    def filesystem(self, version: str) -> Path:
        return self.package("filesystem", version, {
            "etc/os-release": Path("../usr/lib/os-release"),
            "etc/issue": f"Arch Linux \\r (\\l) {version}\n",
            "usr/lib/os-release": ARCH.format(version=version),
        }, backup=["etc/issue"])

    def pacman(self, *args, check=True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["pacman", "--root", self.root, "--config", self.config, "--hookdir", self.root / "etc/pacman.d/hooks",
             "--logfile", self.scratch / "log", "--cachedir", self.scratch, "--noconfirm", *args],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertNotIn("failed to execute", result.stdout)
        return result

    def assert_ferox(self):
        ours = (OVERLAY / "usr/share/ferox/os-release").read_text()
        self.assertEqual((self.root / "etc/os-release").read_text(), ours)
        self.assertTrue((self.root / "etc/os-release").is_symlink())
        self.assertEqual((self.root / "etc/issue").read_text(), (OVERLAY / "etc/issue").read_text())
        self.assertEqual((self.root / "etc/hostname").read_text(), "ferox\n")

    def test_install_upgrade_and_reinstall_keep_ferox(self):
        self.pacman("-Udd", self.filesystem("1-1"))
        self.assert_ferox()
        self.pacman("-Udd", self.filesystem("2-1"))
        self.assert_ferox()
        self.pacman("-Udd", self.filesystem("2-1"))
        self.assert_ferox()
        self.assertRegex(self.pacman("-Q").stdout, r"filesystem 2-1")

    def test_hook_is_what_keeps_it(self):
        """Control: without the hook the same upgrade turns the system back into Arch."""
        (self.root / "usr/share/libalpm/hooks/00-ferox-os-release.hook").unlink()
        self.pacman("-Udd", self.filesystem("1-1"))
        self.assertTrue(re.search(r"^ID=arch$", (self.root / "etc/os-release").read_text(), re.MULTILINE))

    def test_plain_overlay_file_would_break_the_build(self):
        """Control: why the overlay does not simply ship /usr/lib/os-release."""
        shutil.copy(OVERLAY / "usr/share/ferox/os-release", self.root / "usr/lib/os-release")
        result = self.pacman("-Udd", self.filesystem("1-1"), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("exists in filesystem", result.stdout)

    def test_microcode_image_is_kept_for_the_installer(self):
        self.pacman("-Udd", self.package("intel-ucode", "1-1", {"boot/intel-ucode.img": "microcode"}))
        self.assertEqual((self.root / "usr/share/ferox/live/boot/intel-ucode.img").read_text(), "microcode")


if __name__ == "__main__":
    unittest.main()
