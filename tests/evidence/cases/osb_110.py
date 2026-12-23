"""OSB-110: the kernel's own decoders for the initramfs."""
import evidence
from early_fixture import CONFIGURATION
from ferox_image import initramfs, kernel

ticket = evidence.Ticket(
    "OSB-110", "Initial archive capability fixture",
    limits=("Only the first bytes of an archive decide which decoder is used, so only those are here.",))


def options(work):
    return kernel.read_options((work / "config.x86_64").read_bytes())


@ticket.reference("Compare a cpio archive with zstd compression with the reviewed configuration.",
                  expected="Record the supported input representation.",
                  require={"chosen": {"framing": "newc", "compression": "zstd", "option": "CONFIG_RD_ZSTD"},
                           "firstPart": {"framing": "newc", "compression": "none", "option": "CONFIG_BLK_DEV_INITRD"}},
                  inputs=(CONFIGURATION,))
def zstd_archive(work):
    known = options(work)
    return {"chosen": initramfs.check_encoding(initramfs.ENCODINGS["zstd"][0], known),
            "firstPart": initramfs.check_encoding(b"070701", known),
            "decoders": {name: known.get(option, "n") for name, (_, option) in initramfs.ENCODINGS.items()}}


@ticket.contrasting("Use the frame format of the lz4 program, which libarchive reads and the kernel does not.",
                    expected="Fail the archive compatibility check before assembly.",
                    require={"refused": [{"code": "unknown-encoding", "path": "/encoding", "subject": None, "related": []}]},
                    inputs=(CONFIGURATION,))
def later_userspace_only(work):
    return {"refused": evidence.refusals(lambda: initramfs.check_encoding(bytes.fromhex("04224d186440a7"), options(work)))}


@ticket.contrasting("Keep zstd, but build the kernel without its decoder.",
                    expected="Fail the archive compatibility check before assembly.",
                    require={"refused": [{"code": "unsupported-encoding", "path": "/encoding", "subject": "CONFIG_RD_ZSTD",
                                          "related": []}]}, inputs=(CONFIGURATION,))
def decoder_not_built(work):
    return {"refused": evidence.refusals(lambda: initramfs.check_encoding(
        initramfs.ENCODINGS["zstd"][0], options(work) | {"CONFIG_RD_ZSTD": "n"}))}
