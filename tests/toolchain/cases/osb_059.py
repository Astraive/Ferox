"""OSB-059: an ISO writer is judged by the boot entries in what it wrote."""
import subprocess

import evidence
from ferox_image import iso_layout, targets

ticket = evidence.Ticket(
    "OSB-059", "ISO writer feature report",
    limits=("The boot images are fillers. This shows where a firmware would look, not that anything starts.",
            "The boot options follow those that mkarchiso uses for the profile's two boot modes."))
POLICY = "image/targets.json"
XORRISO = """xorriso -as mkisofs -quiet -iso-level 3 -full-iso9660-filenames -joliet -joliet-long -rational-rock
    -eltorito-boot boot/isolinux.bin -eltorito-catalog boot/boot.cat
    -no-emul-boot -boot-load-size 4 -boot-info-table
    -isohybrid-mbr mbr.bin --mbr-force-bootable -partition_offset 16
    -append_partition 2 C12A7328-F81F-11D2-BA4B-00A0C93EC93B esp.img -isohybrid-gpt-basdat
    -eltorito-alt-boot -e --interval:appended_partition_2:all:: -no-emul-boot -output written.iso tree"""
# libarchive writes ISO files too, with one boot image at most.
BSDTAR = """bsdtar --create --format=iso9660 --file written.iso --directory tree
    --options boot=boot/isolinux.bin,boot-type=no-emulation,boot-load-size=4 ."""


def write(work, command: str) -> dict:
    """Let a writer make the ISO, and accept the file only with an entry for each included firmware."""
    policy = targets.decode((work / "targets.json").read_bytes())
    firmware = tuple(row.firmware for row in policy.rows if row.decision.status == "included")
    (work / "tree/boot").mkdir(parents=True)
    (work / "tree/boot/isolinux.bin").write_bytes(b"filler for the BIOS loader\n" * 200)
    (work / "mbr.bin").write_bytes(b"filler for boot code".ljust(432, b"."))
    (work / "esp.img").write_bytes(b"filler for the UEFI partition\n".ljust(1 << 20, b"."))
    subprocess.run(command.split(), cwd=work, check=True, capture_output=True)
    layout, accepted = iso_layout.inspect(work / "written.iso"), []
    refused = evidence.refusals(lambda: accepted.append(iso_layout.accept(work / "written.iso", work / "ferox.iso",
                                                                         firmware)))
    files = sorted(path.name for path in work.glob("*.iso"))
    (work / "ferox.iso").unlink(missing_ok=True)  # its bytes hold the time
    return {"entries": accepted[0] if accepted else None, "refused": refused, "files": files,
            "catalog": [entry["platform"] for entry in layout["catalog"]]}


@ticket.reference("Write a small dual-boot ISO with xorriso, the writer of the image build.",
                  expected="Each required entry is found, with where it points.",
                  require={"refused": [], "catalog": ["bios", "uefi"], "files": ["ferox.iso"]}, inputs=(POLICY,))
def writer_of_the_build(work):
    return write(work, XORRISO)


@ticket.contrasting("Write the same tree with bsdtar, which knows a single boot image and no partition table.",
                    expected="Each missing entry is named, and the reduced ISO is not kept.",
                    require={"entries": None, "files": [], "catalog": ["bios"], "refused": [
                        {"code": "missing-boot-entry", "path": "/layout", "subject": name, "related": []}
                        for name in ("mbr-boot-code", "el-torito-uefi", "efi-system-partition")]}, inputs=(POLICY,))
def writer_with_one_entry(work):
    return write(work, BSDTAR)
