"""Fast checks of ferox-restore on loop devices, with the outline of an installed Ferox. Nothing is started.

    sudo python3 -B -m unittest discover -s tests/recovery -v

Needs root, loop devices, sfdisk, partx, mkfs.btrfs and mkfs.fat. The real restore, with restarts and power cuts, is tested
by vm_restore_test.py. mv of Ubuntu 24.04 cannot exchange two names yet, so a stand-in asks the kernel for it.
"""
import errno
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/installer"))

from disk_contents import attached, blank, command, fingerprint, mounted, partitions, write  # noqa: E402

RESTORE = ROOT / "image/profile/airootfs/usr/local/bin/ferox-restore"
KERNEL = "vmlinuz-linux"
CORE = bytes(range(256)) * 200
IN_NAMESPACE = """
trap : HUP INT TERM
mount -t tmpfs tmpfs /run && echo "$1" >/run/cmdline && mount --bind /run/cmdline /proc/cmdline
left=$2; shift 2; "$@"; status=$?
{ grep /run/ferox-restore /proc/mounts; ls -d /run/ferox-restore.*; } >"$left" 2>/dev/null
exit $status
"""
EXCHANGE = """#!/bin/sh
case "$*" in *--exchange*) ;; *) exec /usr/bin/mv "$@" ;; esac
for last; do before=$previous previous=$last; done
exec python3 -c 'import ctypes, os, sys
if ctypes.CDLL(None, use_errno=True).renameat2(-100, sys.argv[1].encode(), -100, sys.argv[2].encode(), 2):
    sys.exit(os.strerror(ctypes.get_errno()))' "$before" "$last"
"""
# Counts each command of the script itself, and sends it a signal right before the one with the given number. A signal that
# arrives while another program runs is the same: the shell acts on it when that program has ended.
STOP = """
stop_number=0
stop_here() {
    [[ $BASHPID == $$ ]] || return 0
    ((++stop_number))
    case "$STOP_AT" in
        log) printf '%s %s\\n' "$stop_number" "${BASH_COMMAND%%$'\\n'*}" >>"$STOP_LOG" ;;
        "$stop_number") kill -s "$STOP_WITH" $$ ;;
        *) ((stop_number < STOP_AT)) || [[ -z "$STOP_AGAIN" ]] || kill -s "$STOP_WITH" $$ ;;
    esac
}
set -o functrace
trap stop_here DEBUG
"""


def snapshots(root):
    """Every subvolume with what identifies it, so that one more, one fewer or another one shows."""
    rows = [line.split() for line in command("btrfs", "subvolume", "list", "-u", "-q", str(root)).splitlines()]
    return {row[-1]: (row[1], row[8], row[10]) for row in rows}


def device_number(value):
    return f"{os.major(value)}:{os.minor(value)}"


def edit_rows(output, key):
    try:
        result = json.loads(output)[key]
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(f"unreadable {key} fixture identity") from error
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise RuntimeError(f"unreadable {key} fixture identity")
    return result


class EditAttachment:
    """A test-owned loop attachment whose observed identity also gates cleanup.

    A loop pathname is reusable. Once its identity is unknown or mismatched,
    do not detach it by name, even on error. Normal cleanup rechecks ownership
    before detaching. This is not an atomic protection against concurrent
    reconfiguration between a successful readback and detach.
    """

    def __init__(self, image):
        self.image = Path(image).resolve(strict=True)
        self.backing = self.image.stat()
        if not stat.S_ISREG(self.backing.st_mode):
            raise RuntimeError("the recovery edit fixture is not a regular image")
        self.loop_number = None
        self.uncertain = False

    def __enter__(self):
        self.disk = command("losetup", "--find", "--show", "--partscan", str(self.image)).strip()
        return self

    def identity(self):
        if self.uncertain:
            raise RuntimeError("the recovery edit attachment identity is uncertain")
        try:
            if not re.fullmatch(r"/dev/loop[0-9]+", self.disk):
                raise RuntimeError(f"not a loop fixture attachment: {self.disk}")
            current = self.image.stat()
            if (current.st_dev, current.st_ino) != (self.backing.st_dev, self.backing.st_ino):
                raise RuntimeError("the recovery edit backing image changed")
            loop = Path(self.disk).stat()
            if not stat.S_ISBLK(loop.st_mode):
                raise RuntimeError(f"{self.disk} is not a block device")
            records = edit_rows(command("losetup", "--list", "--json", "--output", "NAME,BACK-FILE,BACK-INO,BACK-MAJ:MIN,MAJ:MIN",
                                        self.disk, timeout=5), "loopdevices")
            number = device_number(loop.st_rdev)
            # Bind the returned path, loop device number and actual backing
            # file inode/device, not merely a reused name.
            if (len(records) != 1 or records[0].get("name") != self.disk or records[0].get("back-file") != str(self.image)
                    or str(records[0].get("back-ino")) != str(self.backing.st_ino)
                    or records[0].get("back-maj:min") != device_number(self.backing.st_dev)
                    or records[0].get("maj:min") != number
                    or (self.loop_number is not None and number != self.loop_number)):
                raise RuntimeError(f"{self.disk} does not identify the owned fixture {self.image.name}")
        except BaseException:
            self.uncertain = True
            raise
        self.loop_number = number
        return number

    def __exit__(self, kind, error, traceback):
        if self.uncertain or self.loop_number is None:
            message = (f"fixture cleanup refused to detach an unverified or mismatched loop attachment: {self.disk} stays attached, "
                       "and later tests of this run can find it as another Ferox disk")
            if error is None:
                raise RuntimeError(message)
            error.add_note(message)
            return
        try:
            self.identity()
            command("losetup", "--detach", self.disk, timeout=5)
        except Exception as cleanup:
            if error is None:
                raise
            error.add_note(f"fixture cleanup did not complete: {type(cleanup).__name__}")


def edit_partition(attachment):
    """Verify a reattached fixture before the judge mounts its third partition.

    The initial partitioning helper already waits for device nodes. A later
    attachment can also have an asynchronous partition scan. Never retry a
    write or mount: only observe this exact attachment and its partition.
    """
    disk = attachment.disk
    loop_number = attachment.identity()
    part = f"{disk}p3"
    # A failed update is not evidence of a usable partition. Unlike the old
    # unchecked call, retain its error and refuse before probing or mounting.
    command("partx", "--update", disk, timeout=5)
    # udev can make the kernel read the table again, which removes the partitions and adds them with new numbers.
    subprocess.run(["udevadm", "settle", "--timeout=5"], capture_output=True)
    deadline = time.monotonic() + 5
    bound_number = None
    while (remaining := deadline - time.monotonic()) > 0:
        devices = edit_rows(command("lsblk", "--list", "--json", "--paths", "--output", "NAME,TYPE,PKNAME,PARTN,MAJ:MIN", disk,
                                    timeout=min(remaining, 2)), "blockdevices")
        parents = [row for row in devices if row.get("name") == disk]
        if len(parents) != 1 or parents[0].get("type") != "loop" or parents[0].get("maj:min") != loop_number:
            attachment.uncertain = True
            raise RuntimeError(f"{disk} does not identify the expected loop parent")
        found = [row for row in devices if row.get("name") == part]
        if found:
            row = found[0]
            number = row.get("maj:min")
            if (len(found) != 1 or row.get("type") != "part" or row.get("pkname") not in (disk, Path(disk).name)
                    or not isinstance(number, str) or not re.fullmatch(r"[0-9]+:[0-9]+", number)):
                raise RuntimeError(f"{part} is not partition 3 of the owned loop: {found}")
            same, bound_number = number == bound_number, number
            try:
                node = Path(part).stat()
                partition = Path(f"/sys/class/block/{Path(part).name}/partition").read_text().strip()
            except OSError as error:
                if error.errno not in (errno.ENOENT, errno.ENODEV):
                    raise
                # Not there yet, or the kernel is reading the table again.
            else:
                if not stat.S_ISBLK(node.st_mode) or partition != "3":
                    raise RuntimeError(f"{part} is not the observed block partition: {partition}")
                # Twice the same number, which is also the node's: the partition is settled.
                if same and number == device_number(node.st_rdev):
                    attachment.identity()
                    return part
        if (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(0.1, remaining))
    raise RuntimeError(f"the owned fixture partition {part} did not become ready within 5 seconds")


@unittest.skipUnless(os.geteuid() == 0, "needs root for loop devices")
class RestoreTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="ferox-restore-test-")
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.left, self.bin = self.work / "left", self.work / "bin"
        write(self.bin, "mv", EXCHANGE).chmod(0o755)
        self.image = self.work / "disk.img"
        self.uuid = self.make(self.image)

    def make(self, image):
        """An installed Ferox: the current system has another package, another password and one more account than the snapshot."""
        blank(image)
        with attached(image) as disk:
            bios, efi, root = partitions(disk, "label: gpt\nsize=1MiB, name=ferox-bios\nsize=512MiB, type=uefi, name=ferox-efi\n"
                                         "size=8GiB, name=ferox-root\n")
            with open(bios, "wb") as file:
                file.write(b"changed when it was installed".ljust(4096) + CORE[4096:])
            # A kernel without FAT cannot test with it. The command only mounts what is there.
            if subprocess.run(["modprobe", "vfat"], capture_output=True).returncode:
                command("mkfs.ext4", "-q", efi)
            else:
                command("mkfs.fat", "-F", "32", efi)
            with mounted(efi) as top:
                write(top, "EFI/BOOT/BOOTX64.EFI", CORE)
                write(top, "EFI/ferox/grubx64.efi", CORE)
            command("mkfs.btrfs", "--quiet", "--label", "ferox", root)
            uuid = command("blkid", "-p", "-s", "UUID", "-o", "value", root).strip()
            with mounted(root) as top:
                for name in ("@", "@home", "@log", "@snapshots"):
                    command("btrfs", "subvolume", "create", str(top / name))
                system = top / "@"
                write(system, "usr/lib/os-release", "ID=ferox\n")
                write(system, "etc/fstab", f"UUID={uuid}  /  btrfs  subvol=/@  0 0\n")
                write(system, "etc/passwd", "root:x:0:0::/root:/bin/bash\nanna:x:1000:1000::/home/anna:/bin/bash\n")
                write(system, "etc/shadow", "anna:old:1::::::\n")
                write(system, "var/lib/pacman/local/less-1-1/desc", "less\n")
                for name in ("usr/lib/systemd/systemd", "usr/bin/bash"):
                    write(system, name, "program\n").chmod(0o755)
                write(system, "usr/lib/modules/7.0.0/modules.dep", "")
                for name in (KERNEL, "initramfs-linux.img"):
                    write(system, f"boot/{name}", "old\n")
                write(system, "boot/grub/grub.cfg", f"linux /@/boot/{KERNEL} root=UUID={uuid} rw rootflags=subvol=@\n")
                write(system, "boot/grub/x86_64-efi/core.efi", CORE)
                write(system, "boot/grub/i386-pc/core.img", CORE)
                command("btrfs", "subvolume", "snapshot", "-r", str(system), str(top / "@snapshots/installed"))
                write(system, "etc/shadow", "anna:new:1::::::\n")
                write(system, "etc/passwd", (system / "etc/passwd").read_text() + "bert:x:1001:1001::/home/bert:/bin/bash\n")
                write(system, "var/lib/pacman/local/nano-1-1/desc", "nano\n")
                write(system, "etc/changed", "yes\n")
                write(top, "@home/anna/letter", "dear\n")
        return uuid

    def edit(self, act, image=None):
        with EditAttachment(image or self.image) as attachment:
            part = edit_partition(attachment)
            with mounted(part) as top:
                return act(top)

    def run_command(self, *options, images=(), stdin="", own=False, path=None, stop=None, clean=True):
        """Run it with the disk attached. own=True: this computer runs from the system on that disk."""
        disks = []
        for image in images or (self.image,):
            disks.append(command("losetup", "--find", "--show", "--partscan", str(image)).strip())
            subprocess.run(["partx", "--update", disks[-1]], capture_output=True)
        try:
            cmdline = f"root=UUID={self.uuid} rw" if own else "archisobasedir=ferox"
            options = [option.format(*disks) for option in options]
            result = subprocess.run(self.arguments(cmdline, options), input=stdin, capture_output=True, text=True, timeout=120,
                                    env=self.environment(path) | (stop or {}))
            if clean:
                self.assertEqual(self.left.read_text(), "")
            return result.returncode, result.stdout + result.stderr
        finally:
            for disk in disks:
                command("losetup", "--detach", disk)

    def arguments(self, cmdline, options):
        return ["unshare", "--mount", "--propagation", "private", "sh", "-c", IN_NAMESPACE, "sh", cmdline, str(self.left),
                str(RESTORE), *options]

    def environment(self, path=None):
        return os.environ | {"LC_ALL": "C.UTF-8", "PATH": f"{path or self.bin}:{self.bin}:{os.environ['PATH']}"}

    # --- looking ---------------------------------------------------------------------------------

    def test_list_and_preview_change_nothing(self):
        before = fingerprint(self.image)
        status, output = self.run_command()
        self.assertEqual(status, 0, output)
        self.assertRegex(output, r"installed +\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
        self.assertRegex(output, r"free about [\d.]+ [GM]iB")
        status, output = self.run_command("--snapshot", "installed")
        self.assertEqual(status, 0, output)
        for text in ("packages that would go:       nano-1-1", "accounts that would go:       bert", "older password is valid:   anna",
                     "Not touched: /home, /var/log", "To undo the restore", "Preview only: nothing was changed"):
            self.assertIn(text, output)
        self.assertEqual(fingerprint(self.image), before)

    def refused(self, options, reason, status=1, **more):
        before = fingerprint(self.image)
        got, output = self.run_command(*options, **more)
        self.assertEqual(got, status, output)
        self.assertRegex(output, reason)
        self.assertEqual(fingerprint(self.image), before, output)
        return output

    def test_a_snapshot_that_is_not_complete_is_refused(self):
        restore = ("--snapshot", "bad", "--restore", "--confirm", "bad")
        self.refused(restore, "there is no such snapshot")

        def damaged(path, change=None):
            def act(top):
                if (top / "@snapshots/bad").exists():
                    command("btrfs", "subvolume", "delete", str(top / "@snapshots/bad"))
                command("btrfs", "subvolume", "snapshot", str(top / "@"), str(top / "@snapshots/bad"))
                target = top / "@snapshots/bad" / path
                if change is None:
                    target.unlink()
                else:
                    target.write_text(change)
                command("btrfs", "property", "set", "-t", "subvol", str(top / "@snapshots/bad"), "ro", "true")
            return act

        for path, change, reason in (
                (f"boot/{KERNEL}", None, "it has no kernel"), ("boot/initramfs-linux.img", "", "its kernel linux is not complete"),
                ("etc/fstab", "UUID=other / btrfs\n", "does not name this file system"), ("usr/bin/bash", None, "no shell"),
                ("usr/lib/os-release", "ID=arch\n", "holds no Ferox"), ("usr/lib/modules/7.0.0/modules.dep", None, "no kernel modules"),
                ("boot/grub/grub.cfg", "# ferox: unfinished installation\n", "no boot menu"),
                ("boot/grub/grub.cfg", f"linux /@/boot/vmlinuz-linux-lts root=UUID={self.uuid} rw\ninitrd /@/boot/initramfs-linux.img\n",
                 "its boot menu starts /boot/vmlinuz-linux-lts, which it does not have"),
                ("boot/grub/grub.cfg", f"linux /@/boot/{KERNEL} root=UUID={self.uuid} rw\ninitrd /@/boot/intel-ucode.img /@/boot/initramfs-linux.img\n",
                 "its boot menu starts /boot/intel-ucode.img, which it does not have")):
            with self.subTest(path):
                self.edit(damaged(path, change))
                output = self.refused(restore, reason)
                self.assertIn("Nothing was changed.", output)
        self.edit(lambda top: command("btrfs", "property", "set", "-t", "subvol", str(top / "@snapshots/bad"), "ro", "false"))
        self.refused(restore, "it can be written")

    def test_boot_code_that_fits_neither_system_is_refused(self):
        def other_modules(top):
            write(top, "@/boot/grub/x86_64-efi/core.efi", b"another version")

        # The snapshot still fits: no reason to stop.
        self.edit(other_modules)
        self.assertEqual(self.run_command("--snapshot", "installed")[0], 0)
        with attached(self.image) as disk:
            subprocess.run(["partx", "--update", disk], capture_output=True)
            with mounted(f"{disk}p2") as top:
                write(top, "EFI/BOOT/BOOTX64.EFI", b"a third version")
        self.refused(("--snapshot", "installed", "--restore", "--confirm", "installed"), "belongs neither to this snapshot nor to the current")

    def test_wrong_use_is_refused(self):
        for options in (("--restore",), ("--snapshot",), ("--snapshot", "a", "--take", "b"), ("--take", "a", "--delete", "b"),
                        ("--reason", "x"), ("--confirm", "x"), ("--nonsense",)):
            with self.subTest(options):
                self.refused(options, "Usage:", status=2)
        self.refused(("--snapshot", "installed", "--restore", "--confirm", "other"), "is not the same name")
        self.refused(("--snapshot", "../@home"), "cannot be the name of a snapshot")
        self.refused(("--snapshot", "installed", "--restore"), "needs a terminal")
        self.refused(("--disk", "/dev/null"), "is not a disk")

    # --- several disks ------------------------------------------------------------------------------

    def test_with_two_systems_one_has_to_be_chosen(self):
        other = self.work / "other.img"
        self.make(other)
        images = (self.image, other)
        before = [fingerprint(image) for image in images]
        restore = ("--snapshot", "installed", "--restore", "--confirm", "installed")
        status, output = self.run_command(*restore, images=images)
        self.assertEqual(status, 1, output)
        self.assertIn("There are several Ferox systems. Choose one with --disk:", output)
        self.assertEqual([fingerprint(image) for image in images], before)
        status, output = self.run_command(*restore, "--disk", "{0}", images=images)
        self.assertEqual(status, 0, output)
        self.assertNotEqual(fingerprint(self.image), before[0])
        self.assertEqual(fingerprint(other), before[1])
        # A computer that runs from one of them means that one.
        self.assertIn(self.uuid, self.run_command(images=images, own=True)[1])

    def test_a_copy_of_the_disk_is_refused(self):
        copy = self.work / "copy.img"
        command("cp", "--sparse=always", str(self.image), str(copy))
        status, output = self.run_command("--disk", "{0}", images=(self.image, copy))
        self.assertEqual(status, 1, output)
        self.assertIn("the same file system UUID", output)

    # --- changing ------------------------------------------------------------------------------------

    def test_restore_and_undo(self):
        old = self.edit(snapshots)
        status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed")
        self.assertEqual(status, 0, output)
        kept = re.search(r"The replaced system is (replaced-\S+)\.", output)[1]
        new = self.edit(snapshots)
        self.assertEqual(new.keys(), old.keys() | {f"@{kept}"})
        self.assertEqual(new[f"@{kept}"], old["@"])
        self.assertEqual({name: new[name] for name in old if name != "@"}, {name: old[name] for name in old if name != "@"})

        def look(top):
            return [(top / place / "etc/changed").exists() for place in ("@", f"@{kept}")], (top / "@home/anna/letter").read_text(), \
                command("diff", "-r", str(top / "@"), str(top / "@snapshots/installed"))
        self.assertEqual(self.edit(look), ([False, True], "dear\n", ""))

        time.sleep(1.1)  # the name has the second in it
        status, output = self.run_command("--snapshot", kept, "--restore", "--confirm", kept)
        self.assertEqual(status, 0, output)
        self.assertEqual(self.edit(lambda top: command("diff", "-r", str(top / "@"), str(top / f"@{kept}"))), "")

    def test_newer_boot_code_keeps_its_modules(self):
        def update_grub(top):
            for name in ("x86_64-efi/core.efi", "i386-pc/core.img"):
                write(top, f"@/boot/grub/{name}", CORE[::-1])
            write(top, "@/boot/grub/x86_64-efi/new.mod", "new\n")
        self.edit(update_grub)
        with attached(self.image) as disk:
            subprocess.run(["partx", "--update", disk], capture_output=True)
            with open(f"{disk}p1", "r+b") as file:
                file.write(CORE[::-1])
            with mounted(f"{disk}p2") as top:
                write(top, "EFI/BOOT/BOOTX64.EFI", CORE[::-1])
                write(top, "EFI/ferox/grubx64.efi", CORE[::-1])
        status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed")
        self.assertEqual(status, 0, output)
        self.assertIn("GRUB's modules in /boot stay", output)
        self.assertEqual(self.edit(lambda top: ((top / "@/boot/grub/x86_64-efi/new.mod").exists(), (top / "@/etc/changed").exists())),
                         (True, False))

    def test_a_failure_on_the_way_leaves_the_current_system(self):
        before = self.edit(snapshots)
        for name, script, reason in (
                ("cat", "#!/bin/sh\necho 'cat: ./usr/bin/bash: Input/output error' >&2; exit 1\n", "the snapshot is damaged"),
                ("mv", "#!/bin/sh\necho 'mv: simulated failure' >&2; exit 1\n", "simulated failure"),
                ("sync", "#!/bin/sh\nexit 1\n", "the disk did not take all data")):
            with self.subTest(name):
                broken = self.work / f"broken-{name}"
                write(broken, name, script).chmod(0o755)
                status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed", path=broken)
                self.assertEqual(status, 1, output)
                self.assertIn(reason, output)
                self.assertIn("Not restored. It stopped at:", output)
                self.assertIn("The current system is still in place and unchanged.", output)
                self.assertEqual(self.edit(snapshots), before)

    def test_what_a_cut_leaves_is_told_apart(self):
        # Before the exchange: a copy that nobody used. It goes away.
        self.edit(lambda top: command("btrfs", "subvolume", "snapshot", str(top / "@snapshots/installed"), str(top / "@restoring")))
        before = self.edit(snapshots)
        self.assertIn("A restore was cut off", self.run_command()[1])
        self.assertEqual(self.edit(snapshots), before)
        status, output = self.run_command("--take", "one")
        self.assertEqual(status, 0, output)
        self.assertIn("before it changed the current system", output)
        self.assertEqual(self.edit(snapshots).keys(), before.keys() - {"@restoring"} | {"@snapshots/one"})

        # After the exchange, before the replaced system got its name: that is a system and stays.
        def exchanged(top):
            command("btrfs", "subvolume", "snapshot", str(top / "@snapshots/installed"), str(top / "@new"))
            (top / "@").rename(top / "@restoring")
            (top / "@new").rename(top / "@")
        self.edit(exchanged)
        old = self.edit(snapshots)["@restoring"]
        status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed")
        self.assertEqual(status, 0, output)
        self.assertIn("cut off at its end", output)
        self.assertIn(old, [row for name, row in self.edit(snapshots).items() if name.startswith("@replaced-")])

    def test_take_and_delete(self):
        self.refused(("--take", "installed"), "already")
        self.refused(("--take", "replaced-1"), "are for systems")
        self.refused(("--take", "a/b"), "cannot be the name")
        status, output = self.run_command("--take", "before-update", "--reason", "a new kernel")
        self.assertEqual(status, 0, output)
        self.assertRegex(self.run_command()[1], r"before-update +\d{4}\S+ \S+  a new kernel\n")
        self.refused(("--delete", "missing", "--confirm", "missing"), "there is no snapshot")
        self.refused(("--delete", "before-update"), "needs a terminal")
        self.edit(lambda top: command("btrfs", "subvolume", "create", str(top / "@/var/lib/machines")))
        status, output = self.run_command("--snapshot", "before-update", "--restore", "--confirm", "before-update")
        self.assertIn("Not taken along: /var/lib/machines", output)
        kept = re.search(r"The replaced system is (replaced-\S+)\.", output)[1]
        for name in (kept, "before-update"):
            status, output = self.run_command("--delete", name, "--confirm", name)
            self.assertEqual(status, 0, output)
            self.assertIn(f"Deleted: {name}.", output)
        self.assertEqual(self.edit(snapshots).keys(), {"@", "@home", "@log", "@snapshots", "@snapshots/installed"})
        self.assertIn("It is the last snapshot", self.refused(("--delete", "installed"), "needs a terminal"))

    def test_a_name_that_leads_elsewhere_is_not_followed(self):
        # The list of subvolumes has a line for each. A name with a line end in it can look like another subvolume.
        def prepare(top):
            command("btrfs", "subvolume", "snapshot", str(top / "@"), str(top / "@replaced-1"))
            (top / "@replaced-1/link").symlink_to("/run")
            directory = top / "@replaced-1/x\nID 999 gen 9 top level 5 path @replaced-1/link"
            directory.mkdir(parents=True)
            command("btrfs", "subvolume", "create", str(directory / "sub"))
        self.edit(prepare)
        self.refused(("--delete", "replaced-1", "--confirm", "replaced-1"), "has a name that this does not work with")

    def test_deleting_frees_space(self):
        self.edit(lambda top: write(top, "@/opt/only-here", os.urandom(100 * 1024 ** 2)))
        output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed")[1]
        kept = re.search(r"The replaced system is (replaced-\S+)\.", output)[1]
        used = self.edit(lambda top: int(command("df", "-B1", "--output=used", str(top)).split()[-1]))
        self.assertEqual(self.run_command("--delete", kept, "--confirm", kept)[0], 0)
        self.assertLess(self.edit(lambda top: int(command("df", "-B1", "--output=used", str(top)).split()[-1])), used - 90 * 1024 ** 2)

    def test_little_space_is_refused(self):
        def fill(top):
            def free():
                return int(re.search(r"min: (\d+)", command("btrfs", "filesystem", "usage", "--raw", str(top)))[1])
            number = 0
            while free() > 400 * 1024 ** 2:
                number += 1
                command("fallocate", "-l", str(max(free() // 2, 100 * 1024 ** 2)), str(top / f"@home/filler-{number}"))
                command("btrfs", "filesystem", "sync", str(top))
        self.edit(fill)
        before = self.edit(snapshots)
        for options in (("--take", "more"), ("--snapshot", "installed", "--restore", "--confirm", "installed")):
            status, output = self.run_command(*options)
            self.assertEqual(status, 1, output)
            self.assertRegex(output, r"only \d+ MiB is free .* Delete a snapshot or files first")
        self.assertEqual(self.edit(snapshots), before)

    # --- stopping it at every moment -----------------------------------------------------------------

    def each_stop(self, options, judge, first="open_to_change", signals=("TERM",)):
        """Run it once for each of its commands from `first` on, with a signal right before that command, always from the same
        disk. judge(before, after, status, output, killed) looks at the subvolumes. Returns how many runs there were."""
        base, log, script = self.work / "base.img", self.work / "commands", write(self.work, "stop", STOP)
        command("cp", "--sparse=always", str(self.image), str(base))
        before = self.edit(snapshots)
        stop = {"BASH_ENV": str(script), "STOP_LOG": str(log), "STOP_AT": "log", "STOP_WITH": "", "STOP_AGAIN": ""}
        status, output = self.run_command(*options, stop=stop)
        self.assertEqual(status, 0, output)
        judge(before, self.edit(snapshots), status, output, False)
        commands = log.read_text().splitlines()
        start = next(number for number, line in enumerate(commands, 1) if line.split(" ", 1)[1] == first)
        runs = 0
        for name in signals:
            for number in range(start, len(commands) + 1):
                with self.subTest(signal=name, before=commands[number - 1]):
                    command("cp", "--sparse=always", str(base), str(self.image))
                    more = {"STOP_AT": str(number), "STOP_WITH": name.split()[0], "STOP_AGAIN": name.partition(" ")[2]}
                    killed = name == "KILL"
                    status, output = self.run_command(*options, stop=stop | more, clean=not killed)
                    judge(before, self.edit(snapshots), status, output, killed)
                    runs += 1
        return runs

    def test_a_restore_that_is_stopped_never_loses_a_system(self):
        def judge(before, after, status, output, killed):
            self.assertLessEqual(set(before.values()), set(after.values()), output)  # nothing that was there is gone
            same = self.edit(lambda top: subprocess.run(["diff", "-rq", top / "@", top / "@snapshots/installed"], capture_output=True).returncode == 0)
            if killed:
                # Nothing could clean up. The next change does.
                self.assertTrue(same or after["@"] == before["@"], output)
                status, output = self.run_command("--take", "next")
                self.assertEqual(status, 0, output)
                after = self.edit(snapshots)
                self.assertLessEqual(set(before.values()), set(after.values()), output)
                self.assertEqual(len(after), len(before) + 1 + (after["@"] != before["@"]), output)
            elif after["@"] == before["@"]:
                self.assertEqual(after, before, output)
                self.assertNotEqual(status, 0, output)
                self.assertRegex(output, "Not restored.*in place and unchanged|Nothing was changed")
                self.assertNotIn("Restored:", output)
            else:
                self.assertTrue(same, output)
                self.assertEqual(sum(name.startswith("@replaced-") for name in after), 1, output)
                self.assertIn("Restored: installed.", output)
                self.assertNotRegex(output, "Not restored|unchanged|Nothing was changed")
            self.assertNotIn("@restoring", after, output)

        runs = self.each_stop(("--snapshot", "installed", "--restore", "--confirm", "installed"), judge, signals=("TERM", "INT again", "KILL"))
        self.assertGreater(runs, 100)

    def test_a_deletion_that_is_stopped_says_what_is_gone(self):
        inner = ["@replaced-1/var/lib/machines/foo/bar", "@replaced-1/var/lib/machines/foo", "@replaced-1/var/lib/machines"]

        def replaced(top):
            command("btrfs", "subvolume", "snapshot", str(top / "@"), str(top / "@replaced-1"))
            for path in reversed(inner):
                command("btrfs", "subvolume", "create", str(top / path))
        self.edit(replaced)

        def judge(before, after, status, output, killed):
            gone = before.keys() - after.keys()
            self.assertLessEqual(gone, {"@replaced-1", *inner}, output)
            self.assertEqual({name: before[name] for name in after}, after, output)
            if killed:
                return
            if "@replaced-1" in gone:
                self.assertIn("Deleted: replaced-1.", output)
            elif gone:
                self.assertEqual(re.search("Not deleted: replaced-1. But .* are gone for good: (.*)", output)[1].split(),
                                 [name.removeprefix("@replaced-1") for name in inner if name in gone])
            else:
                self.assertRegex(output, "Nothing was (deleted|changed)")
            self.assertEqual(len(re.findall("(?i)deleted: replaced-1|nothing was", output)), 1, output)
        runs = self.each_stop(("--delete", "replaced-1", "--confirm", "replaced-1"), judge)
        self.assertGreater(runs, 20)

    def test_taking_a_snapshot_that_is_stopped_leaves_no_half_of_one(self):
        # A restore was cut after its exchange. Clearing up after that is part of what can be stopped here.
        def exchanged(top):
            command("btrfs", "subvolume", "snapshot", str(top / "@snapshots/installed"), str(top / "@new"))
            (top / "@").rename(top / "@restoring")
            (top / "@new").rename(top / "@")
        self.edit(exchanged)

        def judge(before, after, status, output, killed):
            self.assertLessEqual(set(before.values()), set(after.values()), output)
            self.assertEqual(before["@"], after["@"], output)
            if killed:
                return
            self.assertEqual("@restoring" in after, "is now replaced-" not in output, output)
            if "@snapshots/more" in after:
                self.assertIn("Taken: more", output)
                self.edit(lambda top: self.assertEqual((command("btrfs", "property", "get", "-t", "subvol", str(top / "@snapshots/more"), "ro"),
                                                        (top / "@snapshots/more/var/lib/ferox/snapshot").read_text().count("=")), ("ro=true\n", 2)))
            else:
                self.assertRegex(output, "No snapshot was taken|Nothing was changed")
                self.assertNotIn("Taken: more", output)
        runs = self.each_stop(("--take", "more"), judge)
        self.assertGreater(runs, 20)

    def test_a_signal_during_the_exchange_stops_nothing(self):
        # The program itself gets the signal too, as with a key of the terminal, while it waits before and after its work.
        program = self.work / "slow"
        exchange = str(self.bin / "mv")
        for name in ("INT", "TERM", "HUP", "QUIT", "PIPE"):
            for moment in ("before", "after"):
                with self.subTest(signal=name, moment=moment):
                    self.assertIn("installed", self.run_command()[1])
                    old = self.edit(snapshots)
                    hit = f"kill -s {name} $PPID; kill -s {name} $$; sleep 0.2"
                    first, last = (hit, ":") if moment == "before" else (":", hit)
                    write(program, "mv", f'#!/bin/sh\ncase "$*" in *--exchange*) ;; *) exec {exchange} "$@" ;; esac\n'
                                         f'{first}\n{exchange} "$@" || exit\n{last}\n').chmod(0o755)
                    status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed", path=program)
                    self.assertEqual(status, 0, output)
                    kept = re.search(r"The replaced system is (replaced-\S+)\.", output)[1]
                    self.assertEqual(self.edit(snapshots)[f"@{kept}"], old["@"])

    def test_only_one_changes_at_a_time(self):
        # The second one starts while the first one reads the snapshot.
        second = self.work / "second"
        write(second, "cat", f"#!/bin/sh\n[ -e /run/tried ] || {{ : >/run/tried; {RESTORE} --take other; }} >&2\nexec /usr/bin/cat \"$@\"\n").chmod(0o755)
        status, output = self.run_command("--snapshot", "installed", "--restore", "--confirm", "installed", path=second)
        self.assertEqual(status, 1, output)
        self.assertIn("another ferox-restore is at work", output)
        self.assertNotIn("@snapshots/other", self.edit(snapshots))

    # --- cancelling -----------------------------------------------------------------------------------

    def converse(self, options, answer):
        disk = command("losetup", "--find", "--show", "--partscan", str(self.image)).strip()
        subprocess.run(["partx", "--update", disk], capture_output=True)
        process, terminal = pty.fork()
        if process == 0:
            arguments = self.arguments("archisobasedir=ferox", options)
            os.execvpe(arguments[0], arguments, self.environment())
        screen, asked, deadline = "", False, time.monotonic() + 60
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 1)[0]:
                try:
                    screen += os.read(terminal, 65536).decode().replace("\r\n", "\n")
                except OSError:
                    break
            if not asked and "Anything else cancels: " in screen:
                asked = True
                time.sleep(0.2)
                if answer is None:
                    os.close(terminal)
                    break
                os.write(terminal, answer.encode())
        else:
            os.kill(process, signal.SIGKILL)
        _, status = os.waitpid(process, 0)
        if answer is not None:
            os.close(terminal)
        command("losetup", "--detach", disk)
        self.assertTrue(asked, screen)
        self.assertEqual(self.left.read_text(), "")
        return os.waitstatus_to_exitcode(status), screen

    def test_cancelling_changes_nothing(self):
        before = fingerprint(self.image)
        for options in (("--snapshot", "installed", "--restore"), ("--delete", "installed")):
            for answer in ("yes\r", "\r", "\x04", "\x03", "Installed\r", None):  # None closes the terminal
                with self.subTest(options=options, answer=answer):
                    status, screen = self.converse(options, answer)
                    self.assertNotEqual(status, 0, screen)
                    self.assertTrue(answer is None or screen.endswith("Nothing was changed.\n"), screen)
                    self.assertEqual(fingerprint(self.image), before)
        status, screen = self.converse(("--snapshot", "installed", "--restore"), "installed\r")
        self.assertEqual(status, 0, screen)
        self.assertNotEqual(fingerprint(self.image), before)


if __name__ == "__main__":
    unittest.main()
