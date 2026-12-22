"""OSB-106: the reader of the medium cannot come from the medium."""
import evidence
from early_fixture import INPUTS, LIMIT, TARGET, open_lab
from ferox_image import early_boot

ticket = evidence.Ticket("OSB-106", "Media reader dependency trace", limits=(LIMIT,))
READER = "kernel/fs/isofs/isofs.ko.zst"


@ticket.reference("Look where the ISO 9660 reader and its dependency are.",
                  expected="All prerequisites are available before candidate discovery.",
                  require={"reader": {"place": "initramfs", "provider": READER}, "needs": ["cdrom"], "openedBy": "archive",
                           "usedBy": "medium-file-system"}, inputs=INPUTS)
def reader_in_initramfs(work):
    lab = open_lab(work)
    report = early_boot.sequence(lab.policy, lab.review, TARGET, lab.places())
    stages = [row["stage"] for row in report["stages"]]
    stage = next(row for row in report["stages"] if "CONFIG_ISO9660_FS" in row["needs"])
    return {"reader": stage["needs"]["CONFIG_ISO9660_FS"], "needs": list(lab.tree.module("isofs").depends),
            "openedBy": stages[early_boot.opened(lab.policy)["initramfs"]], "usedBy": stage["stage"], "stages": stages}


@ticket.contrasting("Leave the reader only in the packed root, which lies on the medium.",
                    expected="Flag the circular bootstrap dependency.",
                    require={"refused": [{"code": "unsatisfied-cycle", "path": "/stages/medium-file-system",
                                          "subject": "CONFIG_ISO9660_FS",
                                          "related": ["stage medium-file-system", READER, "place root", "stage root",
                                                      "stage medium-file-system"]}]},
                    inputs=INPUTS)
def reader_in_the_payload(work):
    lab = open_lab(work)
    places = lab.places(item.path for item in lab.early.modules if item.name != "isofs")
    return {"refused": evidence.refusals(lambda: early_boot.sequence(lab.policy, lab.review, TARGET, places))}
