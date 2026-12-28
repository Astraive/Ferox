"""A small ISO with both boot routes, written by the tools of the image build. The programs are stand-ins with real headers."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import hashlib
import shutil
import struct
import subprocess
import tempfile

from early_fixture import program
import evidence
from ferox_image import boot_path, lock, targets

POLICY = "image/targets.json"
EPOCH = 1797292800
ENTRIES = ("image/profile/syslinux/syslinux.cfg", "image/profile/efiboot/loader/entries/01-ferox.conf",
           "image/profile/efiboot/loader/loader.conf")
INPUTS = (POLICY, *ENTRIES)
LIMIT = ("The loaders, kernel and initramfs are stand-ins on a small medium. Every build follows the same routes on the real "
         "ISO, and the receipt BLD-013/shared-payload has what it found there.")
IDENTITY, OTHER = "2026-12-15-00-00-00-00", "2026-11-01-00-00-00-00"
IMAGE = "a" * 64
BOOT = "ferox/boot/x86_64"
ROOT = b"hsqs stand-in for the root"
MODULES = {"ldlinux.c32": (), "menu.c32": ("libutil.c32",), "libutil.c32": ("libcom32.c32",), "libcom32.c32": ()}


def isolinux() -> bytes:
    """Filler with the loader's name, and room for the table that the ISO writer fills in."""
    return bytes(64) + b"\r\nISOLINUX 0.00 stand-in\0".ljust(4032, b".")


def efi(machine: int, content: bytes = b"") -> bytes:
    """A complete declared optional header for a metadata-only EFI stand-in."""
    magic, fixed = (0x10B, 96) if machine == 0x014C else (0x20B, 112)
    optional = bytearray(fixed + 16 * 8)
    struct.pack_into("<H", optional, 0, magic)
    struct.pack_into("<H", optional, 68, 10)
    struct.pack_into("<I", optional, fixed - 4, 16)
    header = (b"MZ".ljust(60, b"\0") + struct.pack("<I", 64) + b"PE\0\0"
              + struct.pack("<HHIIIHH", machine, 0, 0, 0, 0, len(optional), 2))
    return header + optional + content


@dataclass(frozen=True)
class Loaders:
    """The programs that a computer runs from the medium before the kernel, as the locked packages have them."""
    isolinux: bytes
    boot_code: bytes
    modules: dict[str, bytes]
    uefi: bytes
    uefi_ia32: bytes  # the same program for another processor, from the same package


def packaged_loaders(cache: Path = Path("/var/cache/pacman/pkg")) -> Loaders:
    locked = lock.decode((evidence.ROOT / "image/inputs.lock.json").read_bytes())

    def files(package: str, *names: str) -> list[bytes]:
        filename = next(item.filename for item in locked.packages if (item.target, item.name) == ("image", package))
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["bsdtar", "--extract", "--file", cache / filename, "--directory", directory, *names], check=True)
            return [(Path(directory) / name).read_bytes() for name in names]

    bios, efi_directory = "usr/lib/syslinux/bios", "usr/lib/systemd/boot/efi"
    isolinux_bin, code, *modules = files("syslinux", *(f"{bios}/{name}" for name in ("isolinux.bin", "isohdpfx.bin", *MODULES)))
    return Loaders(isolinux_bin, code, dict(zip(MODULES, modules)),
                   *files("systemd", *(f"{efi_directory}/systemd-boot{name}.efi" for name in ("x64", "ia32"))))


def efi_partition(files: Path, image: Path, serial: str | None = None, epoch: int = EPOCH) -> None:
    """Make the partition as the image build does: mkarchiso's mkfs.fat, and mcopy by name as in image/chroot-build.sh."""
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin", "SOURCE_DATE_EPOCH": str(epoch)}
    subprocess.run(["mkfs.fat", "-C", "-n", "ARCHISO_EFI", "-F", "32", *(["-i", serial] if serial else []), image, "36864"],
                   check=True, capture_output=True, env=environment)
    script = (evidence.ROOT / "image/chroot-build.sh").read_text()
    function = script[script.index("in_order() {"):]
    subprocess.run(["bash", "-euo", "pipefail", "-c", function[:function.index("\n}\n") + 3] + 'in_order -s -i "$@" ::/', "bash",
                    image, *sorted(files.iterdir())], check=True, capture_output=True, env=environment)


def rows(work: Path) -> tuple[targets.Row, ...]:
    return tuple(row for row in targets.decode((work / "targets.json").read_bytes()).rows if row.decision.status == "included")


def filled(work: Path, name: str, identity: str) -> str:
    """The profile's boot entry, with its names filled in as mkarchiso does."""
    return ((work / name).read_text().replace("%INSTALL_DIR%", "ferox").replace("%ARCH%", "x86_64")
            .replace("%ARCHISO_UUID%", identity).replace("%FEROX_IMAGE%", IMAGE))


def unchanged(_tree: Path) -> None:
    pass


def write(work: Path, change: Callable[[Path], None] = unchanged, change_efi: Callable[[Path], None] = unchanged,
          identity: str = IDENTITY, medium: str = IDENTITY, loaders: Loaders | None = None, boot_code: bool = True, keep: bool = False) -> Path:
    """Write the medium `medium` with entries that look for `identity`. The changes edit the files of the ISO and of its EFI system partition before they are packed.

    With the packaged `loaders` it is made like the real image in every step: also with boot code in the first sector and
    with a partition of FAT32. `keep` leaves the files of both trees and the partition there.
    """
    disc, esp, iso = work / "disc", work / "esp", work / "small.iso"
    for tree in (disc, esp):
        (tree / BOOT).mkdir(parents=True)
        (tree / BOOT / "vmlinuz-linux").write_bytes(efi(0x8664, b"kernel stand-in"))
        (tree / BOOT / "initramfs-linux.img").write_bytes(b"initramfs stand-in\n" * 500)
    (disc / "boot/syslinux").mkdir(parents=True)
    (disc / "boot/syslinux/isolinux.bin").write_bytes(isolinux())
    for name, needs in MODULES.items():
        (disc / "boot/syslinux" / name).write_bytes(program(needs, library=True))
    (disc / "boot/syslinux/syslinux.cfg").write_text(filled(work, "syslinux.cfg", identity))
    (disc / "ferox/x86_64").mkdir()
    (disc / "ferox/x86_64/airootfs.sfs").write_bytes(ROOT)
    (disc / "ferox/x86_64/airootfs.sha512").write_text(f"{hashlib.sha512(ROOT).hexdigest()}  airootfs.sfs\n# image {IMAGE}\n")
    (esp / "EFI/BOOT").mkdir(parents=True)
    (esp / "EFI/BOOT/BOOTx64.EFI").write_bytes(efi(0x8664, b"loader stand-in"))
    (esp / "loader/entries").mkdir(parents=True)
    (esp / "loader/entries/01-ferox.conf").write_text(filled(work, "01-ferox.conf", identity))
    (esp / "loader/loader.conf").write_text((work / "loader.conf").read_text())
    if loaders:
        for name, data in (("isolinux.bin", loaders.isolinux), ("isohdpfx.bin", loaders.boot_code), *loaders.modules.items()):
            (disc / "boot/syslinux" / name).write_bytes(data)
        (esp / "EFI/BOOT/BOOTx64.EFI").write_bytes(loaders.uefi)
    change(disc)
    change_efi(esp)
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin", "SOURCE_DATE_EPOCH": str(EPOCH)}
    if loaders:
        efi_partition(esp, work / "esp.img")
    first = "-isohybrid-mbr disc/boot/syslinux/isohdpfx.bin --mbr-force-bootable" if loaders and boot_code else ""
    for command in (*([] if loaders else (["mkfs.fat", "-C", "-n", "ARCHISO_EFI", work / "esp.img", "9216"],
                                          ["mcopy", "-s", "-i", work / "esp.img", *sorted(esp.iterdir()), "::/"])),
                    f"""xorriso -as mkisofs -quiet -iso-level 3 -full-iso9660-filenames -joliet -joliet-long -rational-rock
                    --modification-date={medium.replace("-", "")} -eltorito-boot boot/syslinux/isolinux.bin
                    -eltorito-catalog boot/syslinux/boot.cat -no-emul-boot -boot-load-size 4 -boot-info-table {first}
                    -partition_offset 16 -append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B esp.img
                    -isohybrid-gpt-basdat -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot
                    -output small.iso disc""".split()):
        subprocess.run(command, cwd=work, check=True, capture_output=True, env=environment)
    if not keep:
        clean(work)
    return iso


def clean(work: Path) -> None:
    for name in ("disc", "esp"):
        shutil.rmtree(work / name)
    (work / "esp.img").unlink()


@contextmanager
def real_medium(work: Path, *changes, **options) -> Iterator[Path]:
    """A medium with the packaged loaders. Its files stay beside it until the end; its bytes hold the time of the run."""
    iso = write(work, *changes, loaders=packaged_loaders(), keep=True, **options)
    try:
        yield iso
    finally:
        clean(work)
        iso.unlink()


def follow(work: Path, iso: Path) -> dict:
    """Follow the routes of the medium, and remove it: its bytes hold the time of the run."""
    try:
        return boot_path.follow(boot_path.Medium.open(iso), rows(work))
    finally:
        iso.unlink()


def refused(work: Path, *changes, **options) -> dict:
    return {"refused": evidence.refusals(lambda: follow(work, write(work, *changes, **options)))}


def one(code: str, path: str, subject: str, *related: str) -> list[dict]:
    return [{"code": code, "path": path, "subject": subject, "related": list(related)}]


def appended(name: str, line: str) -> Callable[[Path], None]:
    return lambda tree: (tree / name).write_text((tree / name).read_text() + line + "\n")
