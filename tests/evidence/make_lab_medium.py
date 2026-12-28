#!/usr/bin/env python3
"""Make tests/evidence/fixtures/vm-lab/small.iso.xz again: a small ISO with both boot routes, whose programs are stand-ins.

  python3 -B tests/evidence/make_lab_medium.py OUTPUT.iso.xz

It needs xorriso, mtools and mkfs.fat. Other versions of them write other bytes, and then the record has other digests.
"""
import lzma
from pathlib import Path
import shutil
import stat
import sys
import tempfile

import evidence

sys.path.insert(0, str(evidence.ROOT / "tests/toolchain"))

import boot_medium  # noqa: E402
from early_fixture import cpio, zstd  # noqa: E402
from ferox_image.initramfs import Member  # noqa: E402

# Large enough that the cases can take its second half away.
ARCHIVE = zstd(cpio([Member("init", stat.S_IFREG | 0o755, 0, 0, 0, b"#!/bin/ash\n"),
                     Member("filler", stat.S_IFREG | 0o644, 0, 0, 0, b"stand-in for early programs\n" * 400)]))


def archive(tree: Path) -> None:
    (tree / boot_medium.BOOT / "initramfs-linux.img").write_bytes(ARCHIVE)


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in boot_medium.INPUTS:
            shutil.copyfile(evidence.ROOT / name, work / Path(name).name)
        Path(sys.argv[1]).write_bytes(lzma.compress(boot_medium.write(work, archive, archive).read_bytes(), preset=9))


if __name__ == "__main__":
    main()
