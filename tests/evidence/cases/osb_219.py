"""OSB-219: every file of the medium has an owner and a consumer before the medium is written."""
import evidence
from medium_fixture import INITRAMFS, INPUTS, KERNEL, LIMIT, with_lab

ticket = evidence.Ticket("OSB-219", "ISO asset ownership map", limits=(LIMIT,))


@ticket.reference("Map the files of the medium and of its EFI partition, and follow both boot entries.",
                  expected="Every mandatory asset has an expected owner and consumer.",
                  require={"withoutOwner": [], "entries": {
                      "/boot/syslinux/syslinux.cfg": [f"/{KERNEL}", f"/{INITRAMFS}"],
                      "/loader/entries/01-ferox.conf": [f"/{KERNEL}", f"/{INITRAMFS}"],
                      "partition/loader/entries/01-ferox.conf": [f"/{KERNEL}", f"/{INITRAMFS}"]}},
                  inputs=INPUTS)
def whole_tree(work):
    def look(lab):
        rows = lab.assets()
        return {"withoutOwner": [name for name, row in rows.items() if not row["owner"] or not row["consumer"]],
                "entries": {name: row["leadsTo"] for name, row in rows.items() if "leadsTo" in row}, "map": rows}
    return with_lab(work, look)


@ticket.contrasting("Leave the initramfs out, once on the medium and once in the partition.",
                    expected="Report the unsatisfied loader input before authoring.",
                    require={"tree": [["unsatisfied-input", f"/{INITRAMFS}", ["syslinux"]], ["unsatisfied-input", f"/{INITRAMFS}", ["/boot/syslinux/syslinux.cfg"]],
                                      ["unsatisfied-input", f"/{INITRAMFS}", ["/loader/entries/01-ferox.conf"]]],
                             "partition": [["unsatisfied-input", f"partition/{INITRAMFS}", ["systemd-boot"]],
                                           ["unsatisfied-input", f"partition/{INITRAMFS}", ["partition/loader/entries/01-ferox.conf"]]]}, inputs=INPUTS)
def no_initramfs(work):
    def leave_out(place):
        def look(lab):
            (lab.root / place / INITRAMFS).unlink()
            return [[item["code"], item["path"], list(item["related"])] for item in evidence.refusals(lab.assets)]
        return with_lab(work, look)
    return {place: leave_out(place) for place in ("tree", "partition")}
