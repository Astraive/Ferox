"""OSB-124: the initramfs holds the early modules of one release and lookup files for just these."""
from dataclasses import replace

import evidence
from early_fixture import INPUTS, LIMIT, archive, open_lab
from ferox_image.initramfs import check_modules

ticket = evidence.Ticket("OSB-124", "Packed module subset", limits=(LIMIT,))


@ticket.reference("Pack the reviewed early modules.",
                  expected="All indexed files resolve under the selected kernel release.",
                  require={"release": "7.3.8-arch1-1", "packedIsEarly": True, "outside": []}, inputs=INPUTS)
def early_modules(work):
    lab = open_lab(work)
    tree = check_modules(archive(lab.members()), lab.tree.release, lab.tree)
    return {"release": tree.release, "packedIsEarly": set(tree.files) == set(lab.early.names),
            "outside": [name for name in lab.members() if name.startswith("usr/lib/modules/") and lab.base not in f"{name}/"
                        and name != "usr/lib/modules"], "modules": tree.files}


@ticket.contrasting("Add a module from another release.", expected="Block the inconsistent archive before handoff.",
                    require={"refused": [{"code": "foreign-release",
                                          "path": "/usr~1lib~1modules~17.3.9-arch1-1~1kernel~1fs~1isofs~1isofs.ko.zst",
                                          "subject": "usr/lib/modules/7.3.9-arch1-1/kernel/fs/isofs/isofs.ko.zst",
                                          "related": ["7.3.8-arch1-1"]}]}, inputs=INPUTS)
def other_release(work):
    lab = open_lab(work)
    members = lab.members()
    name = "usr/lib/modules/7.3.9-arch1-1/kernel/fs/isofs/isofs.ko.zst"
    members[name] = replace(members[f"{lab.base}kernel/fs/isofs/isofs.ko.zst"], name=name)
    return {"refused": evidence.refusals(lambda: check_modules(archive(members), lab.tree.release, lab.tree))}


@ticket.contrasting("Keep the lookup files of the full tree.", expected="Block the inconsistent archive before handoff.",
                    require={"codes": ["stale-lookup"]}, inputs=INPUTS)
def full_lookup(work):
    lab = open_lab(work)
    members = lab.members(lookup=lab.lookup(lab.tree.files))
    refused = evidence.refusals(lambda: check_modules(archive(members), lab.tree.release, lab.tree))
    return {"codes": sorted({item["code"] for item in refused}), "refused": refused}
