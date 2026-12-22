"""IMG-004: one ISO starts under both approved firmwares, or it is no result."""

import evidence
from ferox_image import contents, inventory, iso_layout, targets
from ferox_image.lock import decode
from small_medium import EPOCH, FIXTURE, codes, medium

ticket = evidence.Ticket(
    "IMG-004", "Firmware entries of one ISO",
    limits=("A small medium with fillers in place of boot loaders. That the real ISO starts under both firmwares is in "
            "tests/boot/observed; the image workflow also stops a real build that lacks a loader's entry.",
            "Secure Boot and other processors are out of scope for this image, and nothing here is about them."))
POLICY = "image/targets.json"


@ticket.reference("Write the medium, and look for the entries of every included target and for its root.",
                  expected="One ISO has the declared boot entry points and exactly the intended minimal root payload.",
                  require={"entries": ["efi-system-partition", "el-torito-bios", "el-torito-uefi", "mbr-boot-code"], "rootProblems": [],
                           "excluded": True, "kernelLocked": True}, inputs=(FIXTURE, POLICY, "image/inputs.lock.json"))
def both_firmwares(work):
    policy = targets.decode((work / "targets.json").read_bytes())
    lock = decode((work / "inputs.lock.json").read_bytes())
    included = tuple(row.firmware for row in policy.rows if row.decision.status == "included")
    iso, built, packed = medium(work)
    found = iso_layout.representation(iso_layout.inspect(iso), included)
    iso.unlink()
    names = {package.name for package in lock.packages if package.target == "image"}
    return {"entries": sorted(found), "included": sorted(included),
            "excluded": any(row.decision.status != "included" for row in policy.rows),
            "excludedRows": sorted(row.id for row in policy.rows if row.decision.status != "included"),
            "kernelLocked": {"linux", "syslinux", "intel-ucode"} <= names,
            "rootProblems": [str(item) for item in contents.reconcile(inventory.normalized(built, EPOCH), packed)]}


@ticket.contrasting("Leave out the BIOS loader's entry, then the UEFI loader, each time writing the medium anyway.",
                    expected="Fails packaging instead of silently dropping the path.",
                    require={"withoutBiosEntry": [["missing-entry", "/boot/syslinux/syslinux.cfg"]],
                             "withoutUefiLoader": [["missing-entry", "/EFI/BOOT/BOOTx64.EFI"]]}, inputs=(FIXTURE,))
def absent_firmware_input(work):
    from small_medium import describe
    return {name: codes(evidence.refusals(lambda path=path: describe(work, lambda tree: (tree / path).unlink())))
            for name, path in (("withoutBiosEntry", "boot/syslinux/syslinux.cfg"), ("withoutUefiLoader", "EFI/BOOT/BOOTx64.EFI"))}
