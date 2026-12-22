"""A small root and a small medium, made with the tools and the packing of the real image. Needs root."""
from pathlib import Path
import os
import re
import shutil
import subprocess

import evidence
from ferox_image import contents, inventory, live_session, staging

FIXTURE = "tests/toolchain/fixtures/small-medium"
SESSION = "image/live-session.json"
EPOCH = 1_767_312_000  # 2026-01-02, as in the boot entries of the fixture
PROFILE = evidence.ROOT / "image/profile/profiledef.sh"
MARK = "2026-01-02-00-00-00-00"


def owners(work: Path) -> staging.Owners:
    return staging.Owners.of(live_session.decode((work / "live-session.json").read_bytes()).identities)


def checkout(work: Path, name: str, owner: int = 1000, mask: int = 0o022, when: int = EPOCH + 5000, backwards: bool = False) -> Path:
    """The profile as another person's git would leave it: their owner, their mask, their clock, in some order."""
    source, copy = work / "small-medium/profile", work / name
    paths = sorted(source.rglob("*"), reverse=backwards)
    for path in paths:
        target = copy / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            shutil.copyfile(path, target)
            target.chmod((0o777 if path.stat().st_mode & 0o100 else 0o666) & ~mask)
    (copy / "usr/bin/again").symlink_to("tool")
    for number, path in enumerate((copy, *copy.rglob("*"))):
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o777 & ~mask)
        os.chown(path, owner, owner + 1, follow_symlinks=False)
        os.utime(path, (when + number, when + number), follow_symlinks=False)
    return copy


def options() -> list[str]:
    """How profiledef.sh packs the root."""
    return re.findall(r"'([^']+)'", re.search(r"^airootfs_image_tool_options=\((.*)\)$", PROFILE.read_text(), re.M)[1])


def pack(tree: Path, target: Path, epoch: int = EPOCH, **settings: str) -> str:
    subprocess.run(["mksquashfs", tree, target, "-noappend", "-quiet", "-no-progress", *options()], check=True,
                   env={"PATH": "/usr/bin:/bin", "SOURCE_DATE_EPOCH": str(epoch), **settings}, stdout=subprocess.DEVNULL)
    return inventory.file_digest(target)


def unpack(packed: Path, target: Path) -> inventory.Inventory:
    subprocess.run(["unsquashfs", "-quiet", "-no-progress", "-dest", target, packed], check=True, stdout=subprocess.DEVNULL)
    rows = inventory.take(target)
    shutil.rmtree(target)
    return rows


def unchanged(tree: Path) -> None:
    pass


def medium(work: Path, change=unchanged, change_root=unchanged, volume: str = "SMALL"
           ) -> tuple[Path, inventory.Inventory, inventory.Inventory]:
    """Write the small medium. `change` edits its files, and `change_root` its root before that is packed.

    Returns the medium with its root, as built and as packed.
    """
    tree, built = work / "tree", work / "built"
    staging.place(work / "small-medium/profile", built, (0, 0), EPOCH)
    change_root(built)
    for name in ("boot", "EFI", "loader"):
        shutil.copytree(work / "small-medium" / name, tree / name)
    (tree / "small/x86_64").mkdir(parents=True)
    (tree / "small/version").write_text("small\n")
    (tree / f"boot/{MARK}.uuid").touch()
    pack(built, tree / "small/x86_64/airootfs.sfs")
    change(tree)
    packed = unpack(tree / "small/x86_64/airootfs.sfs", work / "unpacked") if (tree / "small/x86_64/airootfs.sfs").exists() else {}
    for path in (tree, *tree.rglob("*")):  # the medium keeps the times of its files
        os.utime(path, (EPOCH, EPOCH))
    (work / "mbr.bin").write_bytes(b"filler for boot code".ljust(432, b"."))
    (work / "esp.img").write_bytes(b"filler for the UEFI partition\n".ljust(1 << 20, b"."))
    subprocess.run("""xorriso -as mkisofs -quiet -iso-level 3 -full-iso9660-filenames -joliet -joliet-long -rational-rock
        -volid {volume} -eltorito-boot boot/syslinux/isolinux.bin -eltorito-catalog boot/syslinux/boot.cat
        -no-emul-boot -boot-load-size 4 -boot-info-table -isohybrid-mbr mbr.bin --mbr-force-bootable -partition_offset 16
        -append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B esp.img -isohybrid-gpt-basdat
        -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot -output small.iso tree""".format(volume=volume).split(),
                   cwd=work, check=True, capture_output=True, env={"PATH": "/usr/bin:/bin", "SOURCE_DATE_EPOCH": str(EPOCH)})
    taken = inventory.take(built)
    for name in ("tree", "built"):
        shutil.rmtree(work / name)
    for name in ("mbr.bin", "esp.img"):
        (work / name).unlink()
    return work / "small.iso", taken, packed


def describe(work: Path, change=unchanged, **options) -> dict:
    iso, built, packed = medium(work, change, **options)
    try:
        layout = contents.read_layout((work / "small-medium/media-layout.json").read_bytes())
        return contents.describe(iso, layout, built, packed, EPOCH)
    finally:
        iso.unlink()


def codes(problems: list[dict]) -> list[list]:
    return [[item["code"], item["subject"]] for item in problems]
