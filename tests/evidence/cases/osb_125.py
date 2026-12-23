"""OSB-125: firmware lies where the driver's own name for it leads."""
import evidence
from early_fixture import INPUTS, LIMIT, archive, open_lab
from ferox_image import modules
from ferox_image.initramfs import Member

ticket = evidence.Ticket(
    "OSB-125", "Archive firmware lookup receipt",
    limits=(LIMIT, "No early module of the reviewed kernel declares firmware, so this driver is made up. In the real initramfs "
            "the only early resource is the processor microcode, which the kernel reads itself."))
NAME, PLACE = "example/disk-2.bin", "usr/lib/firmware/example/disk-2.bin"


def ledger(lab, path):
    """The ledger for a disk driver, with the firmware at one path of the archive."""
    needs = modules.closure(lab.tree, ["example_disk"])
    members = lab.members([*lab.early.names, *needs.names])
    members[path] = Member(path, 0o100644, 0, 0, 0, lab.files[PLACE])
    packed = {name: member.content for name, member in archive(members).members.items() if member.kind == "file"}
    origins = {path: {"package": lab.packages[PLACE]}}
    return modules.firmware_ledger(lab.tree.release, needs, packed, origins)


@ticket.reference("Compare the name that the driver declares with the paths in the archive.",
                  expected="Every mandatory name resolves to an approved resource.",
                  require={"found": {NAME: PLACE}}, inputs=INPUTS)
def exact_name(work):
    rows = ledger(open_lab(work), PLACE)
    return {"found": {row["name"]: row["path"] for row in rows}, "ledger": rows,
            "searched": modules.firmware_paths("7.3.8-arch1-1", NAME)}


@ticket.contrasting("Keep only a later revision with a similar name.", expected="Report the missing exact reference.",
                    require={"refused": [{"code": "missing-firmware", "path": "/example~1disk-2.bin", "subject": NAME,
                                          "related": ["example_disk"]}]}, inputs=INPUTS)
def later_revision(work):
    return {"refused": evidence.refusals(lambda: ledger(open_lab(work), PLACE.replace("disk-2", "disk-3")))}
