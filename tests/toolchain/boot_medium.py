"""A small ISO with both boot routes, written by the tools of the image build. The programs are stand-ins with real headers."""
from collections.abc import Callable
from pathlib import Path
import hashlib
import shutil
import struct
import subprocess

from early_fixture import program
import evidence
from ferox_image import boot_path, targets

POLICY = "image/targets.json"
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


def rows(work: Path) -> tuple[targets.Row, ...]:
    return tuple(row for row in targets.decode((work / "targets.json").read_bytes()).rows if row.decision.status == "included")


def filled(work: Path, name: str, identity: str) -> str:
    """The profile's boot entry, with its names filled in as mkarchiso does."""
    return ((work / name).read_text().replace("%INSTALL_DIR%", "ferox").replace("%ARCH%", "x86_64")
            .replace("%ARCHISO_UUID%", identity).replace("%FEROX_IMAGE%", IMAGE))


def unchanged(_tree: Path) -> None:
    pass


def write(work: Path, change: Callable[[Path], None] = unchanged, change_efi: Callable[[Path], None] = unchanged,
          identity: str = IDENTITY) -> Path:
    """Write the medium. The changes edit the files of the ISO and of its EFI system partition before they are packed."""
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
    change(disc)
    change_efi(esp)
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin", "SOURCE_DATE_EPOCH": "1797292800"}
    for command in (["mkfs.fat", "-C", "-n", "ARCHISO_EFI", work / "esp.img", "9216"],
                    ["mcopy", "-s", "-i", work / "esp.img", *sorted(esp.iterdir()), "::/"],
                    """xorriso -as mkisofs -quiet -iso-level 3 -full-iso9660-filenames -joliet -joliet-long -rational-rock
                    --modification-date=2026121500000000 -eltorito-boot boot/syslinux/isolinux.bin
                    -eltorito-catalog boot/syslinux/boot.cat -no-emul-boot -boot-load-size 4 -boot-info-table
                    -partition_offset 16 -append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B esp.img
                    -isohybrid-gpt-basdat -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot
                    -output small.iso disc""".split()):
        subprocess.run(command, cwd=work, check=True, capture_output=True, env=environment)
    for tree in (disc, esp):
        shutil.rmtree(tree)
    (work / "esp.img").unlink()
    return iso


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
