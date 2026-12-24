#!/usr/bin/env python3
"""Put packages on a disk image with which a test can change an installed Ferox without a network.

    python3 -B tests/recovery/make_packages.py --packages DIRECTORY --out IMAGE

DIRECTORY has the locked package files, as scripts/admit-image-inputs.py admit leaves them. The image is an ext4 file system:
added.pkg.tar.zst is mtools as Arch made it, which the image does not have. less.pkg.tar.zst and linux.pkg.tar.zst are the
locked ones, packed again under another version with one changed file; the kernel only gets bytes behind its end, so it still
starts. grub/ has the modules of this computer's own GRUB, which is another version than Ferox has.
Needs tar, zstd, mkfs.ext4 and the packages grub-pc-bin and grub-efi-amd64-bin. No root.
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def package(folder, name):
    """The one file of a package. Its name ends with version, release and architecture."""
    found = [path for path in folder.glob(f"{name}-*.pkg.tar.zst") if re.fullmatch(rf"{re.escape(name)}-[^-]+-[^-]+-[^-]+\.pkg\.tar\.zst", path.name)]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} files for the package {name}, not one")
    return found[0]


def repack(source, target, work, change):
    tree = work / target.name
    tree.mkdir()
    subprocess.run(["tar", "--extract", "--zstd", "--file", source, "--directory", tree], check=True)
    info = (tree / ".PKGINFO").read_text()
    (tree / ".PKGINFO").write_text(re.sub(r"^pkgver = .*$", "pkgver = 999-1", info, flags=re.MULTILINE))
    (tree / ".MTREE").unlink()
    change(tree)
    names = sorted(path.name for path in tree.iterdir())
    subprocess.run(["tar", "--create", "--zstd", "--owner=0", "--group=0", "--file", target, "--directory", tree, *names], check=True)


def longer(tree):
    for kernel in tree.glob("usr/lib/modules/*/vmlinuz"):
        with kernel.open("ab") as file:
            file.write(b"another build".ljust(512, b"\0"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        work, top = Path(folder), Path(folder) / "top"
        top.mkdir()
        shutil.copyfile(package(args.packages, "mtools"), top / "added.pkg.tar.zst")
        repack(package(args.packages, "less"), top / "less.pkg.tar.zst", work, lambda tree: (tree / "usr/share/less-999").write_text("new\n"))
        repack(package(args.packages, "linux"), top / "linux.pkg.tar.zst", work, longer)
        for platform in ("i386-pc", "x86_64-efi"):
            shutil.copytree(f"/usr/lib/grub/{platform}", top / "grub" / platform)
        args.out.unlink(missing_ok=True)
        subprocess.run(["mkfs.ext4", "-q", "-L", "packages", "-d", top, args.out, "1G"], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
