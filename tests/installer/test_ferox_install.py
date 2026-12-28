"""Fast checks of ferox-install's safety on loop devices. Nothing is installed.

    sudo python3 -B -m unittest discover -s tests/installer -v

Needs root, loop devices, and these commands: mksquashfs, sfdisk, partx, wipefs, mkfs.ext4, mkfs.btrfs,
mkfs.fat, mkswap, dmsetup, getfattr and what disk_contents.py names. Every run has its own mount namespace with a small stand-in for the live
system's image; the real installation is tested by vm_install_test.py.
"""

import os
from pathlib import Path
import pty
import re
import select
import shutil
import struct
import signal
import subprocess
import sys
import tempfile
import termios
import time
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))

import disk_contents  # noqa: E402
from disk_contents import command, fingerprint  # noqa: E402

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"
DISK_BYTES = 9 * 1024 ** 3
CLOSED = "closed"  # an answer that ended the terminal
SOURCE_FILES = (
    "usr/share/ferox/live-only.txt", "usr/share/ferox/installed-differences.txt", "usr/lib/ferox/compare-copy",
    "usr/bin/mkinitcpio", "usr/share/mkinitcpio/hook.preset", "usr/bin/sudo",
    "etc/default/grub", "usr/lib/grub/i386-pc/x", "usr/lib/grub/x86_64-efi/x", "usr/lib/modules/6.0.0/pkgbase",
    "usr/share/ferox/rescue.conf", "usr/share/kbd/keymaps/i386/qwerty/us.map.gz", "usr/share/kbd/keymaps/i386/qwertz/de-latin1.map.gz",
    "usr/share/kbd/keymaps/i386/include/compose.map",
)
# A computer's list of boot entries, and a keyboard, for the installer to look at.
STAND_INS = {
    "loadkeys": "#!/bin/sh\nexit 0\n",
    "efibootmgr": "#!/bin/sh\n[ $# = 0 ] || exit 5\nprintf 'BootCurrent: 0001\\nBootOrder: 0002,0001\\n"
                  "Boot0001* UEFI Disk\\tPciRoot(0x0)\\nBoot0002* Other \\033[31mSystem\\tHD(1)\\n'\n"}
SECRET = "hunter2"
# $1: squashfs stand-in, $2: kernel command line to show, $3: a file for what is left behind, the rest: the command.
# The traps keep this shell alive when its terminal is closed; the installer gets the ordinary signals.
IN_NAMESPACE = f"""
trap : HUP INT TERM
mount -t tmpfs tmpfs /run && mkdir -p /run/archiso/airootfs
mount -t squashfs -o ro,loop "$1" /run/archiso/airootfs
mount -t tmpfs tmpfs /sys/firmware; [ -z "$WITH_UEFI" ] || mkdir /sys/firmware/efi
if [ -n "$2" ]; then echo "$2" >/run/cmdline; mount --bind /run/cmdline /proc/cmdline; fi
left=$3; shift 3; "$@"; status=$?
{{ grep /run/ferox-install /proc/mounts; ls -d /run/ferox-install.*; grep -rl {SECRET} /run; }} >"$left" 2>/dev/null
exit $status
"""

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
        for name, content in (("i18n/SUPPORTED", "de_DE.UTF-8 UTF-8\nde_DE ISO-8859-1\n"), ("zoneinfo/UTC", "TZif2"), ("zoneinfo/Europe/Berlin", "TZif2"),
                              ("zoneinfo/zone.tab", "a list\n")):
            disk_contents.write(tree / "usr/share", name, content)
        cls.bin = cls.shared / "bin"
        for name, content in STAND_INS.items():
            disk_contents.write(cls.bin, name, content).chmod(0o755)
        (tree / "etc/passwd").write_text("root:x:0:0::/root:/bin/bash\n")
        (tree / "etc/group").write_text("root:x:0:\nwheel:x:998:\n")
        cls.source = cls.shared / "source.sfs"
        command("mksquashfs", tree, cls.source, "-noappend", "-quiet", "-no-progress")

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(dir=self.shared))
        self.image = self.work / "disk.img"
        self.left = self.work / "left"

    def attach(self, *options, size=DISK_BYTES):
        """A sparse image as a loop disk."""
        if not self.image.exists():
            with self.image.open("wb") as image:
                image.truncate(size)
        disk = command("losetup", "--find", "--show", "--partscan", *options, self.image).strip()
        self.addCleanup(subprocess.run, ["losetup", "--detach", disk], check=True)
        subprocess.run(["partx", "--update", disk], capture_output=True)  # some kernels do not look by themselves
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
                str(self.source), cmdline, str(self.left), str(INSTALLER), *arguments]

    def environment(self, path="", **more):
        return os.environ | {"FEROX_INSTALL_TEST_LOOP": "1", "LC_ALL": "C.UTF-8", "PATH": f"{path}{self.bin}:{os.environ['PATH']}", "WITH_UEFI": ""} | more

    def install(self, *arguments, cmdline="", stdin="", path="", **more):
        result = subprocess.run(self.arguments(arguments, cmdline), input=stdin, env=self.environment(path, **more),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assert_nothing_left()
        return result.returncode, result.stdout

    def assert_nothing_left(self):
        """No mount, no working directory and no file with the password."""
        self.assertEqual(self.left.read_text(), "")
        self.left.unlink()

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

    def test_refuses_an_inactive_raid_member(self):
        disk_contents.raid_member(self.image, 0)
        self.assert_refused(self.attach(), r"belongs to a storage set \(linux_raid_member\)")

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
                ((*user, *secret, "--erase-disk", disk, "--hostname", "-x"), "pw\n", "cannot be a host name"),
                ((*user, *secret, "--erase-disk", disk, "--keymap", "nonsense"), "pw\n", "This lists them: localectl list-keymaps"),
                ((*user, *secret, "--erase-disk", disk, "--keymap", "compose"), "pw\n", "no keyboard layout"),
                ((*user, *secret, "--erase-disk", disk, "--keymap", "*"), "pw\n", "no keyboard layout"),
                ((*user, *secret, "--erase-disk", disk, "--locale", "de_DE"), "pw\n", "This lists them: grep"),
                ((*user, *secret, "--erase-disk", disk, "--locale", "xx_XX.UTF-8"), "pw\n", "no language"),
                ((*user, *secret, "--erase-disk", disk, "--locale", "x\nde_DE.UTF-8"), "pw\n", "no language"),
                ((*user, *secret, "--erase-disk", disk, "--time-zone", "Mars/Base"), "pw\n", "This lists them: timedatectl list-timezones"),
                ((*user, *secret, "--erase-disk", disk, "--time-zone", "zone.tab"), "pw\n", "no time zone"),
                ((*user, *secret, "--erase-disk", disk, "--time-zone", "../../../etc/passwd"), "pw\n", "no time zone"),
                ((*user, *secret, "--erase-disk", disk, "--boot-entry"), "pw\n", "has started with BIOS")):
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

    def installer_process(self):
        """The installer itself, below the shell that prepared its namespace."""
        for path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                words = path.read_bytes().split(b"\0")
            except OSError:
                continue
            if words[1:2] == [str(INSTALLER).encode()]:
                return int(path.parent.name)
        self.fail("the installer does not run")

    def converse(self, disk, answers, *options, **more):
        """Run the interactive installer on a terminal; answer each question; return status and screen.

        An answer is text to type, or a function that gets the terminal and returns the text, or None to type nothing."""
        # Without a word about the firmware, the questions about the choices are answered already.
        choices = () if more else ("--keymap", "us", "--locale", "C.UTF-8", "--time-zone", "UTC")
        process, terminal = pty.fork()
        if process == 0:
            arguments = self.arguments(("--disk", disk, "--install", *choices, *options))
            os.execvpe(arguments[0], arguments, self.environment(**more))
        self.echo = None
        screen, answers = "", list(answers)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 1)[0]:
                try:
                    data = os.read(terminal, 65536)
                except OSError:  # the terminal closes with the last process on it
                    break
                screen += data.decode().replace("\r\n", "\n")
                self.echo = bool(termios.tcgetattr(terminal)[3] & termios.ECHO)
            if answers and re.search(answers[0][0], screen):
                time.sleep(0.2)  # a password prompt appears just before the echo is off
                answer = answers.pop(0)[1]
                if callable(answer) and (answer := answer(terminal)) is CLOSED:
                    break
                if answer is not None:
                    os.write(terminal, answer.encode())
        else:
            os.kill(process, signal.SIGKILL)
        _, status = os.waitpid(process, 0)
        if self.echo is not None and not screen.endswith(CLOSED):
            try:
                os.close(terminal)
            except OSError:  # an answer has closed it
                pass
        self.assertEqual(answers, [], screen)
        self.assert_nothing_left()
        return os.waitstatus_to_exitcode(status), screen

    def terminate(self, _terminal):
        os.kill(self.installer_process(), signal.SIGTERM)

    def close_terminal(self, terminal):
        os.close(terminal)
        return CLOSED

    def test_every_way_to_cancel_at_every_question(self):
        disk = self.attach()
        before = fingerprint(self.image)
        # Each question, a right answer, and wrong ones with their message.
        questions = (
            ("Name of the first user: ", "someone\r", {"Bad Name\r": "cannot be a user name", "root\r": "already used", "\r": "cannot be a user name"}),
            (r"Keyboard layout.*\(Enter: us\): ", "\r", {"nonsense\r": "no keyboard layout"}),
            (r"Language.*\(Enter: C.UTF-8\): ", "\r", {"nonsense\r": "no language"}),
            (r"Time zone.*\(Enter: UTC\): ", "\r", {"nonsense\r": "no time zone"}),
            (r"boot list\?.*\(Enter: no\): ", "\r", {"nonsense\r": "neither yes nor no"}),
            ("Password for someone: ", f"{SECRET}\r", {"\r": "password is empty"}),
            # A space at the end is part of the password.
            ("The same password again: ", f"{SECRET}\r", {"other\r": "passwords differ", f"{SECRET} \r": "passwords differ"}),
            ("Anything else cancels: ", f"{disk}\r", {"yes\r": "Cancelled.", f"{disk}p1\r": "Cancelled.", "\r": "Cancelled."}))
        ways = {"end of input": ("\x04", "Cancelled."), "Ctrl-C": ("\x03", ""), "SIGTERM": (self.terminate, ""),
                "closed terminal": (self.close_terminal, "")}
        for number, (question, _, wrong) in enumerate(questions):
            for name, (answer, message) in {**{f"wrong answer {text!r}": (text, told) for text, told in wrong.items()}, **ways}.items():
                with self.subTest(question=question, way=name):
                    answers = [(asked, right) for asked, right, _ in questions[:number]]
                    # An empty password is noticed when it was given twice.
                    repeat = [("again: ", "\r")] if question.startswith("Password") and name.startswith("wrong") else []
                    # A wrong choice is noticed when all of them were made.
                    more = [(asked, right) for asked, right, _ in questions[number + 1:5]] if 0 < number < 5 and name.startswith("wrong") else []
                    if number == 0 and name.startswith("wrong"):
                        more = [(asked, right) for asked, right, _ in questions[1:5]]
                    status, screen = self.converse(disk, [*answers, (question, answer), *more, *repeat], WITH_UEFI="1")
                    self.assertNotEqual(status, 0, screen)
                    self.assertIn(message, screen)
                    self.assertNotIn("==>", screen)
                    self.assertNotIn(SECRET, screen)
                    self.assertEqual(fingerprint(self.image), before)
                    if name != "closed terminal":  # nobody can read a last line there
                        self.assertEqual(screen.rstrip("\n").splitlines()[-1], f"Nothing was written to {disk}.")
                        self.assertTrue(self.echo, "the terminal still hides what is typed")
        # The table did not pass because the questions lead nowhere: the right answers start to write.
        status, screen = self.converse(disk, [(asked, right) for asked, right, _ in questions], WITH_UEFI="1")
        self.assertIn(f"==> Partitioning {disk}", screen)
        self.assertNotEqual(fingerprint(self.image), before)

    def test_several_signals_at_once_do_not_stop_the_clean_up(self):
        disk = self.attach()
        before = fingerprint(self.image)

        def hang_up(terminal):
            process = self.installer_process()
            self.close_terminal(terminal)
            try:
                for _ in range(100):
                    os.kill(process, signal.SIGHUP)
                    time.sleep(0.0005)
            except ProcessLookupError:
                pass
            return CLOSED
        for _ in range(10):
            self.converse(disk, [("first user: ", "someone\r"), ("Password for someone: ", hang_up)])  # looks for what is left
        self.assertEqual(fingerprint(self.image), before)

    # --- the choices ------------------------------------------------------------------------

    def test_a_part_of_a_set_is_taken_only_when_that_is_asked_for(self):
        disk_contents.raid_member(self.image, 0)
        disk = self.attach()
        self.assert_refused(disk, "If nothing needs it any more, --erase-set-member accepts it")
        before = fingerprint(self.image)
        status, output = self.install("--disk", disk, "--erase-set-member")
        self.assertEqual(status, 0, output)
        self.assertIn("a part of a storage set (linux_raid_member). Other disks of the set can become unreadable", output)
        self.assertEqual(fingerprint(self.image), before)
        # One that is in use stays refused.
        try:
            command("dmsetup", "create", "ferox-set", "--table", f"0 2048 linear {disk} 0")
        except RuntimeError as error:
            self.skipTest(f"this kernel has no device mapper: {error}")
        try:
            status, output = self.install("--disk", disk, "--erase-set-member")
        finally:
            command("dmsetup", "remove", "ferox-set")
        self.assertEqual(status, 1, output)
        self.assertIn("is in use by", output)

    def test_the_boot_entries_are_shown_only_when_one_would_be_added(self):
        disk = self.attach()
        _, output = self.install("--disk", disk, WITH_UEFI="1")
        self.assertNotIn("UEFI Disk", output)
        self.assertIn("Not changed: every other disk, and the computer's own list of boot entries.", output)
        status, output = self.install("--disk", disk, "--boot-entry", WITH_UEFI="1")
        self.assertEqual(status, 0, output)
        self.assertIn("in the order 0002,0001:\n  Boot0001* UEFI Disk\n  Boot0002* Other [31mSystem\n  An entry \"Ferox\" would be added", output)
        self.assertIn("To take it away later: efibootmgr --delete-bootnum", output)

    def test_it_can_be_read_line_by_line_without_colors(self):
        """What a screen reader or a narrow terminal gets: only text, and everything that matters before its question."""
        disk = self.attach()
        command("mkfs.ext4", "-q", "-L", "holiday-photos", self.partition(disk))
        status, screen = self.converse(disk, [
            ("first user: ", "someone\r"), ("Keyboard.*: ", "\r"), ("Language.*: ", "\r"), ("Time zone.*: ", "\r"), ("boot list.*: ", "\r"),
            ("Password for someone: ", f"{SECRET}\r"), ("again: ", f"{SECRET}\r"), ("Anything else cancels: ", "no\r")], WITH_UEFI="1", TERM="dumb")
        self.assertEqual(status, 1, screen)
        self.assertRegex(screen, r"^[\n\x20-\x7e]*$")
        self.assertLessEqual(max(map(len, screen.splitlines())), 80, max(screen.splitlines(), key=len))
        question = screen.index("Anything else cancels: ")
        self.assertLess(screen.index("Ctrl-C cancels at any time"), screen.index("Name of the first user"))
        self.assertLess(screen.index("What is on it now (all of it would be lost)"), screen.index("Password for someone"))
        last = screen[screen.index("The same password again"):question].splitlines()
        self.assertEqual([line.split(",")[0] for line in last if line.startswith("Disk: ")], [f"Disk: {disk}"])
        self.assertEqual(last[last.index(f"Lost: {disk}p1") + 1], "  holds files, but no system that is recognised")
        self.assertEqual(last[-1], f"This ERASES ALL of {disk}. To go ahead, type the full disk path.")

    def test_a_long_step_says_that_it_goes_on(self):
        disk = self.attach()
        slow = self.work / "slow"
        disk_contents.write(slow, "wipefs", '#!/bin/sh\ncase "$*" in *--quiet\\ --all*) sleep 17; exit 1 ;; esac\nexec /usr/sbin/wipefs "$@"\n').chmod(0o755)
        status, output = self.install("--disk", disk, "--erase-disk", disk, "--user", "someone", "--password-stdin", stdin="pw\n", path=f"{slow}:")
        self.assertEqual(status, 1, output)
        self.assertRegex(output, r"==> Partitioning \S+\n    still at work, since 15 seconds\n\nThe installation did NOT finish")

    # --- the plan --------------------------------------------------------------------------

    def plan(self, disk, *options):
        status, output = self.install("--disk", disk, "--print-plan", *options)
        self.assertEqual(status, 0, output)
        lines = output.splitlines()
        self.assertEqual(lines.pop(), f"Nothing was written to {disk}.")  # on standard error
        return lines

    def test_the_same_state_gives_the_same_plan(self):
        disk = self.attach()
        command("mkfs.ext4", "-q", "-L", "holiday-photos", self.partition(disk))
        before = fingerprint(self.image)
        first = self.plan(disk, "--user", "someone")
        self.assertEqual(self.plan(disk, "--user", "someone"), first)
        values = dict(line.split("=", 1) for line in first)
        self.assertEqual(len(values), len(first))
        self.assertEqual(first[0], "ferox-install-plan=1")
        # The same disk, connected again: only what is declared to vary differs.
        command("losetup", "--detach", disk)
        command("losetup", "--partscan", disk, str(self.image))
        subprocess.run(["partx", "--update", disk], capture_output=True)
        again = dict(line.split("=", 1) for line in self.plan(disk, "--user", "someone"))
        self.assertEqual({name for name in values if values[name] != again[name]}, set(values["varies"].split()))
        # The preview shows the plan's values.
        _, preview = self.install("--disk", disk, "--user", "someone")
        for name in ("disk.path", "disk.bytes", "now.2.label", "now.signature.1", "layout.3.snapshot", "settings.user",
                     "settings.hostname", "unchanged"):
            self.assertIn(values[name], preview)
        self.assertEqual(fingerprint(self.image), before)

    def test_only_the_plan_of_this_moment_is_carried_out(self):
        disk = self.attach()
        before = fingerprint(self.image)
        plan = self.plan(disk, "--user", "someone")
        file = self.work / "plan"
        arguments = ("--disk", disk, "--erase-disk", disk, "--user", "someone", "--password-stdin", "--plan", str(file))
        for name, changed, message in (
                ("another version", ["ferox-install-plan=2", *plan[1:]], "has the version 2, and only version 1 is known"),
                ("no plan", ["hello"], "is not a plan"), ("empty", [], "is not a plan"),
                ("a line more", [*plan, "settings.extra=1"], "Different: settings.extra"),
                ("a line less", plan[:-1], "Different: unchanged"),
                *((f"changed {line.split('=')[0]}", [*plan[:number], line + "1", *plan[number + 1:]],
                   f"Different: {line.split('=')[0]}\n") for number, line in enumerate(plan) if number)):
            with self.subTest(name):
                file.write_text("\n".join(changed) + "\n")
                status, output = self.install(*arguments, stdin=f"{SECRET}\n")
                self.assertEqual(status, 1, output)
                self.assertIn(message, output)
                self.assertIn(f"Nothing was written to {disk}.", output)
        self.assertEqual(fingerprint(self.image), before)
        file.write_text("\n".join(plan) + "\n")
        _, output = self.install(*arguments, stdin=f"{SECRET}\n")
        self.assertIn(f"==> Partitioning {disk}", output)

    def test_a_disk_that_changed_since_the_preview_is_not_erased(self):
        def new_partition(disk):
            command("mkfs.ext4", "-q", "-L", "new", self.partition(disk))

        def new_file_system(disk):
            command("mkfs.ext4", "-q", "-F", "-L", "new", disk)

        def only_in_the_table(disk):
            # The kernel is not told, so it still shows a disk without partitions.
            command("sfdisk", "--quiet", "--no-reread", "--no-tell-kernel", disk, input="label: gpt\nsize=1GiB\n")

        for change, reason in ((new_partition, "now.2.label"), (new_file_system, "now.1.label"), (only_in_the_table, "now.table")):
            with self.subTest(change.__name__):
                self.image = self.work / f"{change.__name__}.img"
                disk = self.attach()
                seen = []

                def confirm(_terminal):
                    change(disk)
                    command("sync", disk)
                    seen.append(fingerprint(self.image))
                    return f"{disk}\r"

                status, screen = self.converse(disk, [
                    ("first user: ", "someone\r"), ("Password for someone: ", f"{SECRET}\r"),
                    ("password again: ", f"{SECRET}\r"), ("Anything else cancels: ", confirm)])
                self.assertEqual(status, 1, screen)
                self.assertIn(f"{disk} has changed since the preview", screen)
                self.assertRegex(screen, rf"Different: .*{re.escape(reason)}\b")
                self.assertIn(f"Nothing was written to {disk}.", screen)
                self.assertEqual(fingerprint(self.image), seen[0])

    # --- what is on a disk --------------------------------------------------------------------

    def test_the_preview_names_what_is_there_and_leaves_it_alone(self):
        for name, (make, wanted) in disk_contents.DISKS.items():
            with self.subTest(name):
                self.image = self.work / f"{name}.img"
                try:
                    make(self.image)
                except disk_contents.Unavailable as error:
                    self.skipTest(f"Not run: {error}")
                before = fingerprint(self.image)
                disk = self.attach()
                status, output = self.install("--disk", disk)
                self.assertEqual(status, 0, output)
                self.assertEqual(fingerprint(self.image), before)
                if name == "windows" and subprocess.run(["modprobe", "vfat"], capture_output=True).returncode:
                    self.assertIn("a file system (vfat) that cannot be read", output)  # not called empty either
                    continue
                for text in wanted:
                    self.assertIn(text, output)
                if name == "damaged-table":  # partx has read the second copy for the kernel
                    self.assertIn('ext4 "still-there"', output)

    def test_the_plan_of_an_installed_system_is_the_same_each_time(self):
        disk_contents.ferox_finished(self.image)
        disk = self.attach()
        first = self.plan(disk)
        # The fixture is physically partitioned BIOS, EFI, root. Bind the
        # classification to each exact path and partition identity, not an lsblk
        # row number; still compare every line of all repeated plans.
        values = dict(line.split("=", 1) for line in first)
        self.assertEqual(len(values), len(first))
        paths = {key.removesuffix(".path"): value for key, value in values.items()
                 if re.fullmatch(r"now\.[0-9]+\.path", key)}
        self.assertCountEqual(paths.values(), (disk, f"{disk}p1", f"{disk}p2", f"{disk}p3"))
        for path, name, kind, label, holds in (
                (disk, "", "", "", "partitions"),
                (f"{disk}p1", "ferox-bios", "", "", "nothing that is recognised, and only zeros where it was sampled"),
                (f"{disk}p2", "ferox-efi", "vfat", "FEROX_EFI", "files, but no system that is recognised"),
                (f"{disk}p3", "ferox-root", "btrfs", "ferox", "Ferox Linux (prototype)")):
            prefix = next(key for key, value in paths.items() if value == path)
            self.assertEqual(tuple(values[f"{prefix}.{field}"] for field in ("name", "type", "label", "holds")),
                             (name, kind, label, holds))
            if kind:
                self.assertTrue(values[f"{prefix}.uuid"])
        for _ in range(40):
            self.assertEqual(self.plan(disk), first)

    def test_a_mount_would_have_changed_a_disk_that_was_cut_off(self):
        disk_contents.linux_cut_off(self.image)
        before = fingerprint(self.image)
        disk = self.attach()
        with disk_contents.mounted(f"{disk}p1"):
            pass
        self.assertNotEqual(fingerprint(self.image), before)

    def test_another_disk_under_the_same_path_is_not_erased(self):
        disk = self.attach()
        other = self.work / "other.img"
        with other.open("wb") as image:
            image.truncate(DISK_BYTES)
            image.seek(5 * 1024 ** 2)
            image.write(b"precious")
        before = fingerprint(other)

        def swap(_terminal):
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


@unittest.skipUnless(os.geteuid() == 0, "needs root to give files to other owners")
class CompareCopyTest(unittest.TestCase):
    """The comparison of the copied system with the image, on two small trees."""

    OVERLAY = INSTALLER.parents[3]
    TOOL = OVERLAY / "usr/lib/ferox/compare-copy"
    LISTS = (OVERLAY / "usr/share/ferox/live-only.txt", OVERLAY / "usr/share/ferox/installed-differences.txt")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.image, self.disk = Path(directory.name) / "image", Path(directory.name) / "disk"
        for name in ("usr/bin/less", "usr/bin/nano", "usr/lib/system-systemd\\x2dcryptsetup.slice", "etc/fstab", "etc/shadow", "version",
                     "home/live/.bashrc", "proc/ignored", "usr/bin/newuidmap"):
            disk_contents.write(self.image, name, f"{name}\n")
        (self.image / "usr/bin/more").symlink_to("less")
        command("setcap", "cap_setuid+ep", str(self.image / "usr/bin/newuidmap"))
        command("cp", "--archive", str(self.image), str(self.disk))
        # What every installation does.
        shutil.rmtree(self.disk / "home/live")
        (self.disk / "version").unlink()
        disk_contents.write(self.disk, "home/anna/.bashrc", "hers\n")
        disk_contents.write(self.disk, "etc/fstab", "UUID=1 / btrfs\n")
        (self.disk / "proc/ignored").unlink()

    def compare(self, **environment):
        return subprocess.run([self.TOOL, self.image, self.disk, *self.LISTS], capture_output=True, text=True,
                              env=os.environ | environment)

    def test_only_listed_differences_are_silent(self):
        result = self.compare()
        self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        shown = [line.split(":")[0].split("\x1c")[0] for line in self.compare(FEROX_SHOW_EXPECTED="1").stdout.splitlines()]
        self.assertEqual(shown, ["expected changed /etc/fstab", "expected added /home/anna", "expected added /home/anna/.bashrc",
                                 "expected missing /home/live", "expected missing /home/live/.bashrc", "expected missing /version"])

    def test_each_other_difference_is_named(self):
        def change(path, act):
            return lambda: act(self.disk / path)

        for name, damage, line in (
                ("one byte", change("usr/bin/less", lambda path: path.write_text("usr/bin/lesS\n")), "changed /usr/bin/less"),
                ("missing", change("usr/bin/nano", Path.unlink), "missing /usr/bin/nano"),
                ("owner", change("usr/lib/system-systemd\\x2dcryptsetup.slice", lambda path: os.chown(path, 5, 0)),
                 "changed /usr/lib/system-systemd\\x2dcryptsetup.slice"),
                ("mode", change("usr/bin/nano", lambda path: path.chmod(0o4755)), "changed /usr/bin/nano"),
                ("link", change("usr/bin/more", lambda path: (path.unlink(), path.symlink_to("nano"))), "changed /usr/bin/more"),
                ("capability", change("usr/bin/newuidmap", lambda path: command("setcap", "-r", str(path))), "changed /usr/bin/newuidmap"),
                ("more", change("usr/bin/new", Path.touch), "added /usr/bin/new"),
                # A path that may have another content may still not have another mode, owner or type.
                ("mode of a listed file", change("etc/shadow", lambda path: path.chmod(0o666)), "changed /etc/shadow"),
                ("owner of a listed file", change("etc/shadow", lambda path: os.chown(path, 0, 5)), "changed /etc/shadow"),
                ("type of a listed file", change("etc/fstab", lambda path: (path.unlink(), path.symlink_to("other"))), "changed /etc/fstab"),
                ("a path of the live system", change("version", lambda path: shutil.copy2(self.image / "version", path)), "left /version")):
            with self.subTest(name):
                shutil.rmtree(self.disk)
                command("cp", "--archive", str(self.image), str(self.disk))
                (self.disk / "version").unlink()
                (self.disk / "etc/shadow").write_text("anna:hash\n")
                damage()
                result = self.compare()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([found.split(":")[0] for found in result.stdout.splitlines()], [line])

    def test_what_cannot_be_read_is_no_agreement(self):
        broken = self.disk.parent / "bin"
        broken.mkdir()
        (broken / "sha256sum").write_text("#!/bin/sh\necho 'Input/output error' >&2\nexit 1\n")
        (broken / "sha256sum").chmod(0o755)
        result = self.compare(PATH=f"{broken}:{os.environ['PATH']}")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Input/output error", result.stderr)


if __name__ == "__main__":
    unittest.main()
