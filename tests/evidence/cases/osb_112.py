"""OSB-112: which module files belong to the selected kernel."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket("OSB-112", "Module tree index", limits=(LIMIT,))


@ticket.reference("Read the one tree that has the reviewed build's module list.",
                  expected="Map each module to its release and stored path.",
                  require={"release": "7.3.8-arch1-1", "count": 16,
                           "sr_mod": "usr/lib/modules/7.3.8-arch1-1/kernel/drivers/scsi/sr_mod.ko.zst"}, inputs=INPUTS)
def one_tree(work):
    lab = open_lab(work)
    index = modules.index(lab.tree)
    return {"release": index["release"], "count": len(index["modules"]), "sr_mod": index["modules"]["sr_mod"], "index": index}


def two_trees(lab):
    other = f"{modules.MODULES}/7.3.9-arch1-1/"
    return lab.files | {other + name.removeprefix(lab.base): data for name, data in lab.files.items()
                        if name.startswith(lab.base)}


@ticket.contrasting("Offer two trees and no selected build.",
                    expected="Return an ambiguous tree result rather than choosing by name.",
                    require={"refused": [{"code": "ambiguous-tree", "path": "/usr/lib/modules", "subject": None,
                                          "related": ["7.3.8-arch1-1", "7.3.9-arch1-1"]}]}, inputs=INPUTS)
def no_selected_build(work):
    files = two_trees(open_lab(work))
    return {"refused": evidence.refusals(lambda: modules.select_tree(files, files.__getitem__))}
