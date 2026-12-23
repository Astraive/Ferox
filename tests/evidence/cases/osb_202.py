"""OSB-202: the whole root against what the packages, the profile and the steps of the build declare."""
import evidence
from ferox_image import inventory, root_files, root_ledger
from ferox_image.documents import Refusal
from root_fixture import EPOCH, INPUTS, LIMIT, Lab, found

ticket = evidence.Ticket("OSB-202", "Full root reconciliation", limits=(LIMIT,))


def reconcile(lab):
    ledger, problems = lab.account()
    _, links = root_ledger.check_links(lab.rows, lab.reviewed["links"])
    changed = root_files.check_packaged(lab.rows, lab.contributed, [name for name in lab.profile if name != "etc"],
                                        lab.reviewed["changed"], {})
    return ledger, [*problems, *links, *changed]


@ticket.reference("Compare all paths of the small root with the native and the generated inventories.",
                  expected="Every item has an owner and a reason for inclusion.",
                  require={"found": [], "without": [], "by": {"build": 4, "holds": 5, "packages": 29,
                                                              "profile": 2}}, inputs=INPUTS)
def every_path(work):
    lab = Lab(work)
    ledger, problems = reconcile(lab)
    counts = {kind: sum(row["by"] == kind for row in ledger.values()) for kind in sorted({row["by"] for row in ledger.values()})}
    return {
        "found": found(problems), "without": [path for path in lab.rows if path not in ledger], "by": counts, "ledger": ledger
    }


@ticket.contrasting("Leave a scratch file in the root.", expected="Return its path and prevent candidate classification.",
                    require={"found": [{"code": "unknown-path", "at": "/var/log/scratch.txt", "related": []}],
                             "frozen": None}, inputs=INPUTS)
def scratch_file(work):
    lab = Lab(work, lambda data: data["generated"].update({"var/log/scratch.txt": {"text": "left over\n"}}))
    problems = reconcile(lab)[1]
    try:  # the build freezes a root only without a finding, and packs only a frozen one
        frozen = lab.on_disk(lambda root: inventory.identity(inventory.finish(root, EPOCH, lab.rows, problems)))
    except Refusal:
        frozen = None
    return {"found": found(problems), "frozen": frozen}
