"""Fast checks of ferox-install's safety on loop devices. Nothing is installed.

    sudo python3 -B -m unittest discover -s tests/installer -v

Needs root, loop devices, and these commands: mksquashfs, sfdisk, partx, wipefs, mkfs.ext4, mkfs.btrfs,
mkfs.fat, mkswap, dmsetup. Every run has its own mount namespace with a small stand-in for the live
system's image; the real installation is tested by vm_install_test.py.
"""

import hashlib
import os
from pathlib import Path
import pty
import re
import select
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zlib

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"
DISK_BYTES = 9 * 1024 ** 3
SOURCE_FILES = (
    "usr/share/ferox/live-only.txt", "usr/bin/mkinitcpio", "usr/share/mkinitcpio/hook.preset", "usr/bin/sudo",
    "etc/default/grub", "usr/lib/grub/i386-pc/x", "usr/lib/grub/x86_64-efi/x", "usr/lib/modules/6.0.0/pkgbase",
)
# $1: squashfs stand-in, $2: kernel command line to show, the rest: the command.
IN_NAMESPACE = """
mount -t tmpfs tmpfs /run && mkdir -p /run/archiso/airootfs
mount -t squashfs -o ro,loop "$1" /run/archiso/airootfs
if [ -n "$2" ]; then echo "$2" >/run/cmdline; mount --bind /run/cmdline /proc/cmdline; fi
shift 2; "$@"; status=$?
if grep -q /run/ferox-install /proc/mounts; then echo "LEFT MOUNTED"; fi
exit $status
"""


def command(*arguments, **options):
    return subprocess.run(arguments, check=True, capture_output=True, text=True, **options).stdout


def fingerprint(image):
    """Hash the disk's content. Zeros count by position only, so a sparse disk is quick to compare."""
    digest = hashlib.sha256()
    with image.open("rb") as source:
        end, size = 0, os.fstat(source.fileno()).st_size
        while end < size:
            try:
                start = os.lseek(source.fileno(), end, os.SEEK_DATA)
            except OSError:  # only a hole is left
                break
            end = os.lseek(source.fileno(), start, os.SEEK_HOLE)
            source.seek(start)
            for position in range(start, end, 4096):
                block = source.read(4096)
                if block.strip(b"\0"):
                    digest.update(f"{position}:".encode() + block)
    return size, digest.hexdigest()


@unittest.skipUnless(os.geteuid() == 0, "needs root for loop devices")
class InstallerSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp(prefix="ferox-installer-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.shared)
        tree = cls.shared / "source"
        for name in SOURCE_FILES:
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_text("linux\n")
        (tree / "etc/passwd").write_text("root:x:0:0::/root:/bin/bash\n")
        (tree / "etc/group").write_text("root:x:0:\nwheel:x:998:\n")
        cls.source = cls.shared / "source.sfs"
        command("mksquashfs", tree, cls.source, "-noappend", "-quiet", "-no-progress")

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(dir=self.shared))
        self.image = self.work / "disk.img"

    def attach(self, *options, size=DISK_BYTES):
        """A sparse image as a loop disk."""
        if not self.image.exists():
            with self.image.open("wb") as image:
                image.truncate(size)
        disk = command("losetup", "--find", "--show", "--partscan", *options, self.image).strip()
        self.addCleanup(subprocess.run, ["losetup", "--detach", disk], check=True)
        return disk

    def partition(self, disk):
        """Put one partition on the disk and return it."""
        command("sfdisk", "--quiet", disk, input="label: gpt\nsize=1GiB\n")
        subprocess.run(["partx", "--update", disk], capture_output=True)
        for _ in range(50):
            if os.path.exists(disk + "p1"):
                return disk + "p1"
            time.sleep(0.1)
        self.fail("the kernel did not show the partition")

    def arguments(self, arguments, cmdline=""):
        return ["unshare", "--mount", "--propagation", "private", "sh", "-c", IN_NAMESPACE, "sh",
                str(self.source), cmdline, str(INSTALLER), *arguments]

    def environment(self, path=""):
        return os.environ | {"FEROX_INSTALL_TEST_LOOP": "1", "LC_ALL": "C.UTF-8", "PATH": path + os.environ["PATH"]}

    def install(self, *arguments, cmdline="", stdin="", path=""):
        result = subprocess.run(self.arguments(arguments, cmdline), input=stdin, env=self.environment(path),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assertNotIn("LEFT MOUNTED", result.stdout)
        return result.returncode, result.stdout

    def assert_refused(self, disk, reason, cmdline=""):
        before = fingerprint(self.image)
        for arguments in (("--disk", disk),
                          ("--disk", disk, "--erase-disk", disk, "--user", "someone", "--password-stdin")):
            status, output = self.install(*arguments, cmdline=cmdline, stdin="secret\n")
            self.assertEqual(status, 1, output)
            self.assertIn("cannot be used", output)
            self.assertRegex(output, reason)
            self.assertIn(f"Nothing was written to {disk}.", output)
        self.assertEqual(fingerprint(self.image), before)

    # --- preview -------------------------------------------------------------------

    def test_preview_writes_nothing(self):
        disk = self.attach()
        before = fingerprint(self.image)
        for arguments in ((), ("--disk", disk)):
            status, output = self.install(*arguments)
            self.assertEqual(status, 0, output)
            self.assertIn("Preview only", output)
        self.assertIn("Signatures found:\n  none", output)
        self.assertEqual(fingerprint(self.image), before)

    def test_preview_shows_what_would_be_lost(self):
        disk = self.attach()
        command("mkfs.ext4", "-q", "-L", "holiday-photos", self.partition(disk))
        before = fingerprint(self.image)
        status, output = self.install("--disk", disk)
        self.assertEqual(status, 0, output)
        self.assertRegex(output, r"gpt")
        self.assertRegex(output, r"ext4 +holiday-photos")
        self.assertRegex(output, r"1 MiB .*\n.* 512 MiB .*\n.* 8\.5 GiB .*Btrfs")
        self.assertEqual(fingerprint(self.image), before)

    # --- refusals --------------------------------------------------------------------

    def test_refuses_a_partition(self):
        disk = self.attach()
        self.assert_refused(self.partition(disk), "a partition, not a whole disk")

    def test_refuses_a_small_disk(self):
        self.assert_refused(self.attach(size=7 * 1024 ** 3), "too small: 7.0 GiB")

    def test_refuses_a_read_only_disk(self):
        self.assert_refused(self.attach("--read-only"), "read-only")

    def test_refuses_a_mounted_disk(self):
        disk = self.attach()
        part = self.partition(disk)
        command("mkfs.ext4", "-q", part)
        mounted = self.work / "mounted"
        mounted.mkdir()
        # Read-only, so that the mount itself does not change the disk between the two looks.
        command("mount", "-o", "ro,noload", part, mounted)
        self.addCleanup(command, "umount", mounted)
        self.assert_refused(disk, f"{part} is in use .*{re.escape(str(mounted))}")

    def test_refuses_active_swap(self):
        disk = self.attach()
        part = self.partition(disk)
        command("mkswap", part)
        command("swapon", part)
        self.addCleanup(command, "swapoff", part)
        self.assert_refused(disk, f"{part} is in use .*(?i:swap)")

    def test_refuses_a_disk_under_device_mapper(self):
        if subprocess.run(["dmsetup", "version"], capture_output=True).returncode != 0:
            self.skipTest("this kernel has no device mapper")
        disk = self.attach()
        name = f"ferox-test-{os.getpid()}"
        command("dmsetup", "create", name, "--table", f"0 2048 linear {disk} 2048")
        self.addCleanup(command, "dmsetup", "remove", "--retry", name)
        self.assert_refused(disk, "in use by dm-")

    def test_refuses_an_inactive_lvm_member(self):
        body = struct.pack("<I8s32s", 32, b"LVM2 001", b"0" * 32).ljust(512 - 20, b"\0")
        checksum = zlib.crc32(body, 0xF597A6CF ^ 0xFFFFFFFF) ^ 0xFFFFFFFF
        disk = self.attach()
        with self.image.open("r+b") as image:
            image.seek(512)
            image.write(struct.pack("<8sQI", b"LABELONE", 1, checksum) + body)
        command("blockdev", "--flushbufs", disk)
        self.assert_refused(disk, r"belongs to a storage set \(LVM2_member\)")

    def btrfs_set(self, disk, members):
        others = []
        for number in range(members - 1):
            image = self.work / f"member-{number}.img"
            with image.open("wb") as file:
                file.truncate(256 * 1024 ** 2)
            others.append(command("losetup", "--find", "--show", image).strip())
            self.addCleanup(subprocess.run, ["losetup", "--detach", others[-1]], check=True)
        command("mkfs.btrfs", "--quiet", "--data", "single", "--metadata", "single", disk, *others)

    def test_refuses_a_member_of_a_btrfs_set(self):
        for members in (2, 10):  # one digit and two
            with self.subTest(members=members):
                self.image = self.work / f"disk-{members}.img"
                disk = self.attach()
                self.btrfs_set(disk, members)
                self.assert_refused(disk, "Btrfs filesystem on several disks")

    def test_accepts_btrfs_on_one_disk(self):
        disk = self.attach()
        self.btrfs_set(disk, 1)
        status, output = self.install("--disk", disk)
        self.assertEqual(status, 0, output)

    def test_refuses_the_live_medium_after_it_was_unmounted(self):
        disk = self.attach()
        part = self.partition(disk)
        command("mkfs.ext4", "-q", part)
        identity = command("blkid", "-p", "-s", "UUID", "-o", "value", part).strip()
        self.assert_refused(disk, "live system was started from",
                            cmdline=f"archisobasedir=ferox archisosearchuuid={identity} console=tty0")

    def test_refuses_what_is_not_a_disk(self):
        for path in ("/dev/null", "/dev/does-not-exist", str(self.shared)):
            status, output = self.install("--disk", path)
            self.assertEqual(status, 1, output)

    # --- confirmation -------------------------------------------------------------------

    def test_a_use_in_another_namespace_stops_it_before_the_first_write(self):
        disk = self.attach()
        part = self.partition(disk)
        command("mkfs.ext4", "-q", part)
        holder = subprocess.Popen(
            ["unshare", "--mount", "--propagation", "private", "sh", "-c",
             'mount -o ro,noload "$1" /mnt && echo mounted && read -r _', "sh", part],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.communicate, "\n")
        self.assertEqual(holder.stdout.readline(), "mounted\n")
        before = fingerprint(self.image)
        status, output = self.install("--disk", disk, "--erase-disk", disk, "--user", "someone", "--password-stdin",
                                      stdin="hunter2\n")
        self.assertEqual(status, 1, output)
        self.assertIn("in use by something else", output)
        self.assertIn(f"Nothing was written to {disk}.", output)
        self.assertEqual(fingerprint(self.image), before)

    def test_unattended_run_needs_every_answer(self):
        disk = self.attach()
        before = fingerprint(self.image)
        user, secret = ("--user", "someone"), ("--password-stdin",)
        for arguments, stdin, message in (
                ((*user, *secret, "--erase-disk", disk + "p1"), "pw\n", "is not the same as"),
                ((*user, *secret, "--erase-disk", disk + "/"), "pw\n", "is not the same as"),
                ((*secret, "--erase-disk", disk), "pw\n", "needs --user"),
                ((*user, "--erase-disk", disk), "pw\n", "needs --password-stdin"),
                ((*user, *secret, "--erase-disk", disk), "", "no password"),
                ((*user, *secret, "--erase-disk", disk), "\n", "password is empty"),
                (("--user", "root", *secret, "--erase-disk", disk), "pw\n", "already used"),
                (("--user", "Bad Name", *secret, "--erase-disk", disk), "pw\n", "cannot be a user name"),
                ((*user, *secret, "--erase-disk", disk, "--hostname", "-x"), "pw\n", "cannot be a host name")):
            with self.subTest(arguments=arguments, stdin=stdin):
                status, output = self.install("--disk", disk, *arguments, stdin=stdin)
                self.assertEqual(status, 1, output)
                self.assertIn(message, output)
                self.assertIn(f"Nothing was written to {disk}.", output)
        for arguments in (("--erase-disk", disk), ("--install",), ("--disk", disk, "--password", "pw"),
                          ("--disk", disk, "--install", "--erase-disk", disk), ("--disk",)):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.install(*arguments)[0], 2)
        self.assertEqual(fingerprint(self.image), before)

    def converse(self, disk, answers):
        """Run the interactive installer on a terminal; answer each question; return status and screen."""
        process, terminal = pty.fork()
        if process == 0:
            arguments = self.arguments(("--disk", disk, "--install"))
            os.execvpe(arguments[0], arguments, self.environment())
        screen, answers = "", list(answers)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 1)[0]:
                try:
                    data = os.read(terminal, 65536)
                except OSError:  # the terminal closes with the last process on it
                    break
                screen += data.decode().replace("\r\n", "\n")
            if answers and re.search(answers[0][0], screen):
                time.sleep(0.2)  # a password prompt appears just before the echo is off
                answer = answers.pop(0)[1]
                os.write(terminal, (answer() if callable(answer) else answer).encode())
        else:
            os.kill(process, 9)
        _, status = os.waitpid(process, 0)
        os.close(terminal)
        self.assertEqual(answers, [], screen)
        self.assertNotIn("LEFT MOUNTED", screen)
        return os.waitstatus_to_exitcode(status), screen

    def test_cancelling_leaves_the_disk_untouched(self):
        disk = self.attach()
        before = fingerprint(self.image)
        name = ("first user: ", "someone\r")
        passwords = ("Password for someone: ", "hunter2\r"), ("password again: ", "hunter2\r")
        confirm = "Anything else cancels: "
        for answers, message in (
                ([name, *passwords, (confirm, "yes\r")], "Cancelled."),
                ([name, *passwords, (confirm, disk + "p1\r")], "Cancelled."),
                ([name, *passwords, (confirm, "\r")], "Cancelled."),
                ([name, *passwords, (confirm, "\x04")], "Cancelled."),
                ([name, *passwords, (confirm, "\x03")], ""),
                ([name, ("Password for someone: ", "\x03")], ""),
                ([("first user: ", "\x04")], "Cancelled."),
                ([name, passwords[0], ("password again: ", "other\r")], "passwords differ"),
                # A space at the end is part of the password.
                ([name, passwords[0], ("password again: ", "hunter2 \r")], "passwords differ")):
            with self.subTest(answers=answers):
                status, screen = self.converse(disk, answers)
                self.assertNotEqual(status, 0, screen)
                self.assertIn(message, screen)
                self.assertIn(f"Nothing was written to {disk}.", screen)
                self.assertNotIn("hunter2", screen)
                self.assertEqual(fingerprint(self.image), before)

    def test_another_disk_under_the_same_path_is_not_erased(self):
        disk = self.attach()
        other = self.work / "other.img"
        with other.open("wb") as image:
            image.truncate(DISK_BYTES)
            image.seek(5 * 1024 ** 2)
            image.write(b"precious")
        before = fingerprint(other)

        def swap():
            command("losetup", "--detach", disk)
            command("losetup", "--partscan", disk, other)
            return disk + "\r"

        status, screen = self.converse(disk, [
            ("first user: ", "someone\r"), ("Password for someone: ", "hunter2\r"),
            ("password again: ", "hunter2\r"), ("Anything else cancels: ", swap)])
        self.assertEqual(status, 1, screen)
        self.assertIn("is not the disk that was shown any more", screen)
        self.assertEqual(fingerprint(other), before)

    # --- failure while writing -------------------------------------------------------------

    def test_a_failure_while_writing_says_so_and_cleans_up(self):
        disk = self.attach()
        broken = self.work / "bin"
        broken.mkdir()
        (broken / "sfdisk").write_text("#!/bin/sh\necho 'simulated failure' >&2\nexit 1\n")
        (broken / "sfdisk").chmod(0o755)
        status, output = self.install("--disk", disk, "--erase-disk", disk, "--user", "someone", "--password-stdin",
                                      stdin="hunter2\n", path=f"{broken}:")
        self.assertEqual(status, 1, output)
        self.assertIn("simulated failure", output)
        self.assertIn(f"The installation did NOT finish. {disk} has been partly written", output)
        self.assertNotIn("Nothing was written", output)
        self.assertNotIn("hunter2", output)


if __name__ == "__main__":
    unittest.main()
