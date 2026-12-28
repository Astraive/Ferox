#!/usr/bin/env python3
"""Disks with content that somebody would lose. The installer has to recognise it and leave it alone.

    sudo python3 -B tests/installer/disk_contents.py DIRECTORY [NAME ...]

Writes one sparse raw image for each name. Needs root, loop devices, sfdisk, mkfs.ext4, mkfs.btrfs, mkfs.fat, mtools, mkntfs,
ntfs-3g and cryptsetup. All data is made up. "Cut off" means a copy of the image that was taken while it was mounted.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time

GIB = 1024 ** 3
DISK_BYTES = 9 * GIB
PASSPHRASE = b"a passphrase for a made-up disk"


class Unavailable(Exception):
    """This machine cannot prepare the disk."""


def command(*arguments, **options):
    try:
        return subprocess.run(arguments, check=True, capture_output=True, text=True, **options).stdout
    except FileNotFoundError as error:
        raise Unavailable(f"{error.filename} is missing") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"{arguments}: {error.stderr}") from error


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


def blank(image):
    with image.open("wb") as file:
        file.truncate(DISK_BYTES)


def detach(disk, timeout=10):
    """Detach a loop device and wait until the kernel has let go of it.

    losetup returns at once, but the device and its partitions stay while something, such as a probe of udev, has them open.
    Whoever looks for disks then still finds this one.
    """
    device = Path("/sys/class/block", Path(disk).name)

    def backing():
        try:
            return (device / "loop/backing_file").read_text()
        except OSError:
            return ""
    image = backing()
    command("losetup", "--detach", disk, timeout=5)
    deadline = time.monotonic() + timeout
    # Another image there means that the device was free and has a new user.
    while (now := backing()) == image != "" or (not now and any(device.glob(f"{device.name}p*"))):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{disk} was still in use {timeout} seconds after it was detached")
        time.sleep(0.1)


@contextmanager
def attached(image, *options):
    disk = command("losetup", "--find", "--show", "--partscan", *options, str(image)).strip()
    try:
        yield disk
    finally:
        detach(disk)


def partitions(disk, script):
    """Write a partition table and return the new partitions."""
    command("sfdisk", "--quiet", disk, input=script)
    count = len([line for line in script.splitlines() if "size=" in line])
    subprocess.run(["partx", "--update", disk], capture_output=True)
    found = [f"{disk}p{number}" for number in range(1, count + 1)]
    for _ in range(50):
        if all(map(os.path.exists, found)):
            return found
        time.sleep(0.1)
    raise RuntimeError(f"the kernel did not show {found}")


@contextmanager
def mounted(device, *options):
    folder = Path(tempfile.mkdtemp())
    try:
        command("mount", *options, device, str(folder))
        try:
            yield folder
        finally:
            command("umount", str(folder))
    finally:
        folder.rmdir()


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def copy(image, to):
    command("cp", "--sparse=always", str(image), str(to))


# --- One function for each disk ----------------------------------------------------


def windows(image):
    blank(image)
    with attached(image) as disk:
        boot, _, system = partitions(disk, "label: gpt\nsize=100MiB, type=uefi, name=\"EFI system partition\"\n"
                                     "size=16MiB, type=E3C9E316-0B5C-4DB8-817D-F92DF00215AE, name=\"Microsoft reserved partition\"\n"
                                     "size=4GiB, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7, name=\"Basic data partition\"\n")
        command("mkfs.fat", "-F", "32", "-n", "SYSTEM", boot)
        command("mmd", "-i", boot, "::/EFI", "::/EFI/Microsoft", "::/EFI/Microsoft/Boot", "::/EFI/Boot")
        for name in ("EFI/Microsoft/Boot/bootmgfw.efi", "EFI/Boot/bootx64.efi"):
            command("mcopy", "-i", boot, "-", f"::/{name}", input="not a program\n")
        command("mkntfs", "--fast", "--label", "Windows", system)
        with mounted(system, "-t", "ntfs-3g") as root:
            write(root, "Windows/System32/ntoskrnl.exe", "not a program\n")
            write(root, "Users/Anna/holiday.jpg", secrets.token_bytes(50 * 1024 ** 2))


def linux_cut_off(image):
    """Ext4 with a journal that has to be replayed."""
    whole = image.with_suffix(".whole")
    blank(whole)
    with attached(whole) as disk:
        part, = partitions(disk, "label: gpt\nsize=4GiB, type=linux, name=home-and-system\n")
        command("mkfs.ext4", "-q", "-L", "holiday-photos", part)
        with mounted(part) as root:
            write(root, "usr/lib/os-release", 'NAME="Made-up Linux"\nPRETTY_NAME="Made-up Linux 12 (test)"\nID=made-up\n')
            (root / "etc").mkdir()
            (root / "etc/os-release").symlink_to("../usr/lib/os-release")
            write(root, "home/anna/photo", secrets.token_bytes(30 * 1024 ** 2))
            command("sync", "--file-system", str(root))
            with write(root, "home/anna/last-words", "saved just before the cut\n").open("ab") as file:
                os.fsync(file.fileno())
            copy(whole, image)
    whole.unlink()


def btrfs_cut_off(image):
    """Btrfs with a log tree that has to be replayed, and the subvolumes of an ordinary installation."""
    whole = image.with_suffix(".whole")
    blank(whole)
    with attached(whole) as disk:
        part, = partitions(disk, "label: gpt\nsize=5GiB, type=linux\n")
        command("mkfs.btrfs", "--quiet", "--label", "data", part)
        with mounted(part) as root:
            command("btrfs", "subvolume", "create", str(root / "root"))
            command("btrfs", "subvolume", "create", str(root / "home"))
            write(root, "root/usr/lib/os-release", 'PRETTY_NAME="Other Linux 41"\nID=other\n')
            (root / "root/etc").mkdir()
            # An absolute link, which must not lead into the live system.
            (root / "root/etc/os-release").symlink_to("/etc/os-release")
            write(root, "home/photo", secrets.token_bytes(30 * 1024 ** 2))
            command("btrfs", "filesystem", "sync", str(root))
            with write(root, "home/last-words", "saved just before the cut\n").open("ab") as file:
                os.fsync(file.fileno())
            copy(whole, image)
    whole.unlink()


def damaged_table(image):
    """A partition table with only its second copy, at the end of the disk."""
    blank(image)
    with attached(image) as disk:
        part, = partitions(disk, "label: gpt\nsize=1GiB, type=linux, name=only-in-the-copy\n")
        command("mkfs.ext4", "-q", "-L", "still-there", part)
    with image.open("r+b") as file:
        file.seek(512)
        file.write(bytes(33 * 512))


def encrypted(image):
    blank(image)
    command("cryptsetup", "luksFormat", "--batch-mode", "--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000",
            "--key-file", "-", str(image), input=PASSPHRASE.decode())


def unknown(image):
    """Data that no program names, far from the start of the disk."""
    blank(image)
    with image.open("r+b") as file:
        file.seek(3 * GIB)
        file.write(secrets.token_bytes(300 * 1024 ** 2))  # more than the distance between two samples


def ferox(image, menu):
    """The outline of an installed Ferox. `menu` is the first line of its boot menu, or None when there is none."""
    blank(image)
    with attached(image) as disk:
        _, boot, system = partitions(
            disk, "label: gpt\nsize=1MiB, type=21686148-6449-6E6F-744E-656564454649, name=ferox-bios\n"
            "size=512MiB, type=uefi, name=ferox-efi\nsize=8GiB, type=linux, name=ferox-root\n")
        command("mkfs.fat", "-F", "32", "-n", "FEROX_EFI", boot)
        command("mkfs.btrfs", "--quiet", "--label", "ferox", system)
        with mounted(system) as root:
            command("btrfs", "subvolume", "create", str(root / "@"))
            write(root, "@/usr/lib/os-release", 'PRETTY_NAME="Ferox Linux (prototype)"\nID=ferox\n')
            if menu:
                write(root, "@/boot/grub/grub.cfg", menu + "\n" + "# as long as a real one\n" * 2000)


def ferox_finished(image):
    ferox(image, "# DO NOT EDIT THIS FILE")


def ferox_unfinished(image):
    ferox(image, "# ferox: unfinished installation")


def ferox_copying(image):
    ferox(image, None)


def ferox_partitioned(image):
    blank(image)
    with attached(image) as disk:
        partitions(disk, "label: gpt\nsize=1MiB, name=ferox-bios\nsize=512MiB, type=uefi, name=ferox-efi\nsize=8GiB, name=ferox-root\n")


def linux_lvm(image):
    """Another Linux on a logical volume, as many installers make it."""
    blank(image)
    group = f"made-up-{os.getpid()}"
    with attached(image) as disk:
        boot, part = partitions(disk, "label: gpt\nsize=512MiB, type=uefi\nsize=8GiB, type=lvm\n")
        command("mkfs.fat", "-F", "32", "-n", "OTHER_EFI", boot)
        command("mmd", "-i", boot, "::/EFI", "::/EFI/other", "::/EFI/Boot")
        for name in ("EFI/other/grubx64.efi", "EFI/Boot/bootx64.efi"):
            command("mcopy", "-i", boot, "-", f"::/{name}", input="not a program\n")
        # Only this disk, whatever else the machine has.
        lvm = ("--devices", part, "--yes", "--quiet")
        command("pvcreate", *lvm, part)
        command("vgcreate", *lvm, group, part)
        try:
            command("lvcreate", *lvm, "--extents", "100%FREE", "--name", "root", group)
            volume = f"/dev/{group}/root"
            command("mkfs.ext4", "-q", "-L", "other-root", volume)
            with mounted(volume) as root:
                write(root, "etc/os-release", 'PRETTY_NAME="Linux on LVM"\nID=lvm-linux\n')
                write(root, "home/anna/photo", secrets.token_bytes(30 * 1024 ** 2))
        finally:
            command("vgchange", *lvm, "--activate", "n", group)


def old_mbr(image):
    """A table of the old kind, with boot code that says its name, two primary partitions and one inside an extended one."""
    blank(image)
    command("sfdisk", "--quiet", str(image), input="label: dos\n1: start=1MiB, size=1GiB, type=83, bootable\n2: start=2GiB, size=4GiB, type=5\n"
                                                   "5: start=3GiB, size=1GiB, type=83\n")
    # By their places, because not every kernel reads such a table.
    for start, label in ((1024 ** 2, "old-boot"), (3 * GIB, "old-home")):
        command("mkfs.ext4", "-q", "-F", "-L", label, "-E", f"offset={start}", str(image), "1G")
    # Prints a line through the BIOS, and stops.
    code = bytes.fromhex("31c08ed8be1b7cac84c07407b40ecd10ebf5f4ebfd") + b"\0" * 6 + b"OLD SYSTEM STARTS\r\n\0"
    with image.open("r+b") as file:
        file.write(code)


def raid_member(image, number, set_id=b"made-up-raid-set"):
    """One of two disks of a mirror, with the superblock that Linux writes (version 1.2, 4 KiB from the start)."""
    blank(image)
    data_start = 2048
    head = struct.pack("<IIII16s32sQiiQIII", 0xA92B4EFC, 1, 0, 0, set_id, b"made-up:0", 0, 1, 0,
                       DISK_BYTES // 512 - data_start, 0, 2, 0).ljust(128, b"\0")
    place = struct.pack("<QQQQII16sBBHI", data_start, DISK_BYTES // 512 - data_start, 8, 0, number, 0,
                        b"made-up-member-%d" % number, 0, 0, 0, 0).ljust(64, b"\0")
    state = struct.pack("<QQQII", 0, 1, 0xFFFFFFFFFFFFFFFF, 0, 128).ljust(64, b"\0")
    roles = struct.pack("<128H", 0, 1, *[0xFFFE] * 126)
    block = bytearray(head + place + state + roles)
    total = sum(struct.unpack(f"<{len(block) // 4}I", block))
    struct.pack_into("<I", block, 216, ((total & 0xFFFFFFFF) + (total >> 32)) & 0xFFFFFFFF)
    with image.open("r+b") as file:
        file.seek(4096)
        file.write(block)


# The disk, and what its preview has to say. The live system can read NTFS; another kernel may only name it.
DISKS = {
    "blank": (blank, ["nothing that is recognised, and only zeros"]),
    "windows": (windows, ["the boot files of Windows", 'ntfs "Windows"']),
    "linux-cut-off": (linux_cut_off, ["holds Made-up Linux 12 (test)", 'ext4 "holiday-photos"', "GiB in use"]),
    "btrfs-cut-off": (btrfs_cut_off, ["holds Other Linux 41", 'btrfs "data"', "GiB in use"]),
    # Linux does not use the second copy of a table by itself. Then the partition is counted, and called what it is: not shown.
    "damaged-table": (damaged_table, ["partition"]),
    "encrypted": (encrypted, ["encrypted (crypto_LUKS): its content cannot be shown"]),
    "unknown": (unknown, ["data that is not recognised"]),
    "ferox-finished": (ferox_finished, ["holds Ferox Linux (prototype)"]),
    "ferox-unfinished": (ferox_unfinished, ["an unfinished installation of Ferox"]),
    "ferox-copying": (ferox_copying, ["an unfinished installation of Ferox"]),
    "ferox-partitioned": (ferox_partitioned, ["an unfinished installation of Ferox"]),
}

# What a computer can have had before, for an installation in its place. Named one by one, they are prepared too.
EARLIER = {"windows": windows, "linux-lvm": linux_lvm, "old-mbr": old_mbr, "stale-raid": lambda image: raid_member(image, 0)}


def main():
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[2:] or DISKS:
        image = folder / f"{name}.img"
        try:
            (EARLIER[name] if name in EARLIER else DISKS[name][0])(image)
        except Unavailable as error:
            image.unlink(missing_ok=True)
            print(f"{name}: Not run: {error}")
            continue
        shutil.chown(image, int(os.environ.get("SUDO_UID", "0")))  # the virtual machines run without root
        print(f"{name}: {image.stat().st_blocks * 512 // 1024 ** 2} MiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
