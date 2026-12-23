#!/usr/bin/env python3
"""Read the packed root with the reader that the start used, and offer that reader a root it cannot unpack.

contents.json.gz has to be beside the ISO, as scripts/build-iso.sh leaves it: the known file is compared with the inventory
that the root was packed from.
"""

from pathlib import Path
import re
import sys

from guest_cases import main

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import contents  # noqa: E402

LOWER = "/run/archiso/airootfs"
BASE = "/run/archiso/bootmnt/ferox/x86_64/airootfs.sfs"
KNOWN = "usr/bin/bash"
OTHER = "/tmp/other-format.sfs"


def packed_root(cases):
    described = contents.read(cases.args.iso.parent / "contents.json.gz")
    if described["image"]["digest"] != f"sha256:{cases.iso_sha256}":
        raise OSError("contents.json.gz is about another image")
    planned, packing = described["root"]["paths"][KNOWN], described["root"]["packing"]
    with cases.boot("payload") as vm:
        cases.log_in(vm)
        reader = cases.ask(vm, "cat /sys/module/squashfs/srcversion")
        seen = {
            "fileSystem": cases.ask(vm, f"findmnt --noheadings --output FSTYPE {LOWER}"),
            "digest": "sha256:" + cases.ask(vm, f"sha256sum <{LOWER}/{KNOWN}").split()[0],
            "state": cases.ask(vm, f"stat --format '%a %u:%g %Y' {LOWER}/{KNOWN}"),
            "payload": "sha256:" + cases.ask(vm, f"sudo sha256sum <{BASE}", 300).split()[0]}
        cases.case(
            "OSB-215/known-file", f"Read /{KNOWN} from the packed root that this start mounted, and the packed root itself.",
            expected="Read a known baseline file and verify its identity.", require={
                "fileSystem": "squashfs", "digest": planned["digest"], "payload": packing["digest"],
                "state": f"{int(planned['mode'], 8):o} {planned['owner']}:{planned['group']} {planned['time']}"
            }, observed={
                **seen, "reader": f"the kernel's squashfs, source version {reader}", "format": packing["format"],
                "compression": packing["compression"]
            })

        # The same superblock, but it names lzma, which mksquashfs can write and Linux cannot read.
        cases.ask(
            vm,
            f"dd if={BASE} of={OTHER} bs=1M count=1 status=none; printf '\\002' | dd of={OTHER} bs=1 seek=20 conv=notrunc status=none"
        )
        cases.ask(vm, "sudo dmesg --clear")
        offered = cases.ask(vm, f"sudo mount -o loop,ro -t squashfs {OTHER} /mnt 2>&1; echo status $?; sudo dmesg --notime")
        absent = cases.ask(vm, "sudo mount -o loop,ro -t squashfs /tmp/absent.sfs /mnt 2>&1; echo status $?")
        mismatch = re.search(r'Filesystem uses "(\w+)" compression\. This is not supported', offered)
        cases.case(
            "OSB-215/other-format",
            "Offer the same reader a copy of the packed root's start that names lzma as its compression, and "
            "then a file that is not there.", expected="Record a format mismatch rather than an absent root.",
            require={"mismatch": "lzma", "mounted": False, "absentSaysMismatch": False, "sessionGoesOn": "squashfs"}, observed={
                "mismatch": mismatch and mismatch[1], "mounted": "status 0" in offered, "said": offered[-600:],
                "absentSaysMismatch": "compression" in absent, "absentSaid": absent[-300:],
                "sessionGoesOn": cases.ask(vm, f"findmnt --noheadings --output FSTYPE {LOWER}")
            })
        vm.settle()
        vm.send("sudo poweroff\r")
        vm.wait_exit(120 * cases.slow)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [packed_root]))
