"""OSB-120: the same selection for another kernel build."""
from dataclasses import replace
import json

import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules
from ferox_image.documents import sha256

ticket = evidence.Ticket(
    "OSB-120", "Kernel transition inventory", limits=(LIMIT, "Both kernels are fixtures. No other real kernel was approved or tried."))
CHOSEN = ("sr_mod", "isofs", "example_disk")


def second_kernel(work):
    """The next release: a new helper module, another firmware revision, and one driver less to load."""
    lab = open_lab(work)
    data = json.loads(json.dumps(lab.data))
    data["release"] = "7.3.9-arch1-1"
    data["modules"]["kernel/drivers/cdrom/cdrom-core.ko.zst"] = {}
    data["modules"]["kernel/drivers/cdrom/cdrom.ko.zst"] = {"depends": ["cdrom-core"]}
    data["modules"]["kernel/example/example-disk.ko.zst"] = {"firmware": ["example/disk-3.bin"]}
    (work / "early-boot-lab.json").write_text(json.dumps(data), encoding="utf-8")
    other = open_lab(work)
    (work / "early-boot-lab.json").unlink()
    vermagic = "7.3.9-arch1-1 SMP preempt mod_unload"
    return lab, replace(other, build=replace(other.build, release="7.3.9-arch1-1", vermagic=vermagic))


@ticket.reference("Resolve the early modules of a second release, and compare them with the first.",
                  expected="Record the changed modules and firmware dependencies.",
                  require={"transition": {
                      "added": ["cdrom_core"], "removed": ["example_bus"], "changed": ["cdrom", "example_disk"],
                      "dependencies": {"cdrom": {"before": [], "after": ["cdrom-core"]},
                                       "example_disk": {"before": ["example-bus"], "after": []}},
                      "firmwareAdded": ["example/disk-3.bin"], "firmwareRemoved": ["example/disk-2.bin"]},
                      "sameModuleList": False}, inputs=INPUTS)
def second_release(work):
    before, after = second_kernel(work)
    trees = before.tree, after.tree
    return {"releases": [tree.release for tree in trees],
            "transition": modules.transition(*(modules.closure(tree, CHOSEN) for tree in trees)),
            "sameModuleList": len({sha256(tree.read("modules.order")) for tree in trees}) == 1}


@ticket.contrasting("Reuse the first build's lookup files unchanged.",
                    expected="Flag inconsistent release ownership before packing.",
                    require={"codes": ["foreign-tree", "missing-lookup", "stale-lookup"]}, inputs=INPUTS)
def reused_lookup(work):
    before, after = second_kernel(work)
    chosen = [modules.closure(lab.tree, CHOSEN).names for lab in (before, after)]
    files = {after.base + after.tree.files[name]: after.files[after.base + after.tree.files[name]] for name in chosen[1]}
    staged = modules.select_tree(files, files.__getitem__)
    refused = evidence.refusals(lambda: modules.audit_lookup(staged, before.lookup(chosen[0])))
    refused += evidence.refusals(lambda: modules.select_tree(after.files, after.files.__getitem__, before.build))
    return {"codes": sorted({item["code"] for item in refused}), "refused": refused}
