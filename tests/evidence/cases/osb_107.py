"""OSB-107: the packed root's format and compression against the kernel's readers."""
import struct

import evidence
from early_fixture import CONFIGURATION, INPUTS, LIMIT, TARGET, open_lab
from ferox_image import early_boot, kernel

ticket = evidence.Ticket(
    "OSB-107", "Root format compatibility matrix",
    limits=(LIMIT, "The superblocks are 96 made-up bytes. The build reads the real one."))


def superblock(number):
    return b"hsqs" + bytes(16) + struct.pack("<H", number) + bytes(74)


@ticket.reference("Compare SquashFS with zstd, the profile's choice, with the reviewed configuration.",
                  expected="Both readers are available before the root mount.",
                  require={"payload": ["squashfs", "zstd"], "decoder": "CONFIG_SQUASHFS_ZSTD", "stage": "root",
                           "reader": {"place": "initramfs", "provider": "kernel/fs/squashfs/squashfs.ko.zst"},
                           "readable": {"gzip": True, "lzma": False, "lzo": True, "xz": True, "lz4": True, "zstd": True}},
                  inputs=INPUTS)
def reviewed_payload(work):
    lab = open_lab(work)
    payload = early_boot.read_payload(superblock(6))
    row = early_boot.check_payload(*payload, lab.options)
    stage = early_boot.sequence(lab.policy, lab.review, TARGET, lab.places())["stages"][-1]
    matrix = early_boot.payload_matrix(lab.options)
    return {"payload": payload, "decoder": row["option"], "stage": stage["stage"], "reader": stage["needs"]["CONFIG_SQUASHFS"],
            "readable": {item["compression"]: item["readable"] for item in matrix}, "matrix": matrix}


def refused(work, number, **changes):
    options = kernel.read_options((work / "config.x86_64").read_bytes()) | changes
    return {"refused": evidence.refusals(lambda: early_boot.check_payload(*early_boot.read_payload(superblock(number)), options))}


@ticket.contrasting("Pack the root with lzma, which mksquashfs can write and Linux cannot read.",
                    expected="Reject the payload and identify the missing decoder.",
                    require={"refused": [{"code": "missing-decoder", "path": "/payload/compression", "subject": "squashfs/lzma",
                                          "related": []}]}, inputs=(CONFIGURATION,))
def no_such_decoder(work):
    return refused(work, 2)


@ticket.contrasting("Keep zstd, but build the kernel without its decoder.",
                    expected="Reject the payload and identify the missing decoder.",
                    require={"refused": [{"code": "missing-decoder", "path": "/payload/compression",
                                          "subject": "CONFIG_SQUASHFS_ZSTD", "related": []}]}, inputs=(CONFIGURATION,))
def decoder_not_built(work):
    return refused(work, 6, CONFIG_SQUASHFS_ZSTD="n")
