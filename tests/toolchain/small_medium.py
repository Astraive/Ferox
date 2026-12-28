"""A small root and a small medium, made with the tools and the packing of the real image. Needs root."""
from collections.abc import Callable, Mapping
from pathlib import Path
import os
import re
import shutil
import subprocess

import evidence
from ferox_image import contents, inventory, live_session, medium as plans, staging

FIXTURE = "tests/toolchain/fixtures/small-medium"
SESSION = "image/live-session.json"
EPOCH = 1_767_312_000  # 2026-01-02, as in the boot entries of the fixture
PROFILE = evidence.ROOT / "image/profile/profiledef.sh"
MARK = "2026-01-02-00-00-00-00"
IDENTITY = "2026-01-02-10-20-30-40"  # of a medium that was planned


def owners(work: Path) -> staging.Owners:
    return staging.Owners.of(live_session.decode((work / "live-session.json").read_bytes()).identities)


def checkout(work: Path, name: str, owner: int = 1000, mask: int = 0o022, when: int = EPOCH + 5000,
             backwards: bool = False) -> Path:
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


def pack(tree: Path, target: Path, epoch: int = EPOCH, extra: tuple[str, ...] = (), **settings: str) -> str:
    subprocess.run(["mksquashfs", tree, target, "-noappend", "-quiet", "-no-progress", *options(), *extra], check=True,
                   env={"PATH": "/usr/bin:/bin", "SOURCE_DATE_EPOCH": str(epoch), **settings}, stdout=subprocess.DEVNULL)
    return inventory.file_digest(target)


def unpack(packed: Path, target: Path) -> inventory.Inventory:
    subprocess.run(["unsquashfs", "-quiet", "-no-progress", "-dest", target, packed], check=True, stdout=subprocess.DEVNULL)
    rows = inventory.take(target)
    shutil.rmtree(target)
    return rows


def unchanged(tree: Path) -> None:
    pass


def author(work: Path, output: str | None, volume: str = "SMALL", uefi: bool = True, identity: str = "", preparer: str = "",
           environment: Mapping[str, str] | None = None) -> str:
    """Write work/tree as mkarchiso does, or without an output only say how many blocks that would take."""
    first = ["-volume_date", "all_file_dates", f"={EPOCH}", "-volume_date", "uuid", identity.replace("-", "")] if identity else []
    partition = """-append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B esp.img -isohybrid-gpt-basdat
        -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot""".split() if uefi else []
    done = subprocess.run([
        "xorriso", "-no_rc", *first,
        *f"""-as mkisofs -quiet -iso-level 3 -full-iso9660-filenames -joliet -joliet-long -rational-rock
        -volid {volume} -eltorito-boot boot/syslinux/isolinux.bin -eltorito-catalog boot/syslinux/boot.cat
        -no-emul-boot -boot-load-size 4 -boot-info-table -isohybrid-mbr mbr.bin --mbr-force-bootable -partition_offset 16""".
        split(), *(["-preparer", preparer] if preparer else []), *partition, "-output", output or "none.iso", "tree",
        *([] if output else ["-print-size"])
    ], cwd=work, check=True, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "SOURCE_DATE_EPOCH": str(EPOCH), **(environment or {})})
    return done.stdout


def fillers(work: Path) -> None:
    (work / "mbr.bin").write_bytes(b"filler for boot code".ljust(432, b"."))
    (work / "esp.img").write_bytes(b"filler for the UEFI partition\n".ljust(1 << 20, b"."))


def planned_medium(work: Path, look: Callable[[Path, dict, Path, Path], dict], uefi: bool = True, later: int = 0,
                   preparer: str = "prepared by Ferox", builder: Mapping[str, str] | None = None) -> dict:
    """Plan a small medium as scripts/image-medium.py does, write it, and let `look` see the medium, its plan and its parts."""
    tree, built, scratch = work / "tree", work / "built", (work / "mbr.bin", work / "esp.img")
    staging.place(work / "small-medium/profile", built, (0, 0), EPOCH)
    for name in ("boot", "EFI", "loader"):
        shutil.copytree(work / "small-medium" / name, tree / name)
    (tree / "small/x86_64").mkdir(parents=True)
    (tree / "small/version").write_text("small\n")
    (tree / f"boot/{IDENTITY}.uuid").touch()
    pack(built, tree / "small/x86_64/airootfs.sfs")
    shutil.rmtree(built)
    for path in (tree, *tree.rglob("*")):  # the clock of this builder; the medium has another time
        os.utime(path, (EPOCH + 5000 + later, EPOCH + 5000 + later))
    fillers(work)
    layout, files = contents.read_layout((work / "small-medium/media-layout.json").read_bytes()), plans.tree(tree)
    sizes = {name: path.stat().st_size for name, path in files.items()} | {"/boot/syslinux/boot.cat": 2048}
    blocks = int(author(work, None, uefi=uefi, identity=IDENTITY, preparer=preparer).split()[-1])
    plan = {
        "names": plans.check_names(sizes, ("iso9660", "joliet", "rockRidge")), "index": plans.index(layout, files, {}, IDENTITY),
        "regions": plans.plan_extents(sizes, (work / "esp.img").stat().st_size, blocks) if uefi else [],
        "partition": {}  # a filler, no file system
    }
    author(work, "small.iso", uefi=uefi, identity=IDENTITY, preparer=preparer, environment=builder)
    try:
        return look(work / "small.iso", plan, tree, work / "esp.img")
    finally:
        shutil.rmtree(tree)
        for path in (*scratch, work / "small.iso"):
            path.unlink(missing_ok=True)


def medium(work: Path, change=unchanged, change_root=unchanged, volume: str = "SMALL", ambient: Mapping[str, str] | None = None
           ) -> tuple[Path, inventory.Inventory, inventory.Inventory]:
    """Write the small medium. `change` edits its files, and `change_root` its root before that is packed.

    `ambient` are more settings for the packer and the writer, such as another time zone.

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
    pack(built, tree / "small/x86_64/airootfs.sfs", **(ambient or {}))
    change(tree)
    packed = unpack(tree / "small/x86_64/airootfs.sfs", work / "unpacked") if (tree /
                                                                               "small/x86_64/airootfs.sfs").exists() else {}
    for path in (tree, *tree.rglob("*")):  # the medium keeps the times of its files
        os.utime(path, (EPOCH, EPOCH))
    fillers(work)
    author(work, "small.iso", volume=volume, environment=ambient)
    taken = inventory.take(built)
    for name in ("tree", "built"):
        shutil.rmtree(work / name)
    for name in ("mbr.bin", "esp.img"):
        (work / name).unlink()
    return work / "small.iso", taken, packed


def describe(work: Path, change=unchanged, finished=unchanged, **options) -> dict:
    """What is in a small medium. `finished` gets the written medium first, and may change it."""
    iso, built, packed = medium(work, change, **options)
    try:
        finished(iso)
        layout = contents.read_layout((work / "small-medium/media-layout.json").read_bytes())
        return contents.describe(iso, layout, built, packed, EPOCH)
    finally:
        iso.unlink()


def codes(problems: list[dict]) -> list[list]:
    return [[item["code"], item["subject"]] for item in problems]
