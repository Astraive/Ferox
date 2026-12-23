"""OSB-224: one medium from the planned files, and none when an entry for a firmware is missing."""
import evidence
from ferox_image import iso_layout, medium as plans
from small_medium import FIXTURE, planned_medium

ticket = evidence.Ticket(
    "OSB-224", "ISO authoring receipt",
    limits=("Fillers stand for the loaders, the kernel and the EFI partition, so nothing here can start. A build does the same with the real files, "
            "and gives its result a name only after that.",))
FIRMWARE = ("bios", "uefi")


@ticket.reference("Plan a small medium, write it with the arguments of the image build, and compare it with the plan.",
                  expected="Produce a single image referencing the common payload.",
                  require={"images": ["small.iso"], "roots": ["/small/x86_64/airootfs.sfs"], "transports": ["efi-system-partition", "el-torito-bios",
                                                                                                       "el-torito-uefi", "mbr-boot-code"],
                           "readers": {"iso9660": 8, "joliet": 8, "rockRidge": 8}}, inputs=(FIXTURE,))
def whole_medium(work):
    def compare(iso, plan, tree, image):
        entries = iso_layout.representation(iso_layout.inspect(iso), FIRMWARE)
        files = plans.compare_index(plan["index"], iso, plans.tree(tree), image)
        return {"images": sorted(path.name for path in work.glob("*.iso")), "roots": [name for name in files if name.endswith(".sfs")],
                "transports": sorted(entries), "readers": plans.compare_names(plan["names"], iso),
                "regions": plans.compare_extents(plan["regions"], plans.extents(iso))["regions"], "payload": sorted(files)}
    return planned_medium(work, compare)


@ticket.contrasting("Write it without the entry for UEFI in the boot catalog and without the partition.",
                    expected="Withhold the incomplete result from candidate promotion.",
                    require={"refused": [["missing-boot-entry", "el-torito-uefi"], ["missing-boot-entry", "efi-system-partition"]], "result": []},
                    inputs=(FIXTURE,))
def without_uefi(work):
    def accept(iso, plan, tree, image):
        refused = [[item["code"], item["subject"]] for item in evidence.refusals(lambda: iso_layout.accept(iso, work / "result.iso", FIRMWARE))]
        return {"refused": refused, "result": sorted(path.name for path in work.glob("*.iso"))}
    return planned_medium(work, accept, uefi=False)
