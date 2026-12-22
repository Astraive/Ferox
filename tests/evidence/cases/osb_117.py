"""OSB-117: lookup files for the staged modules, not for the tree they were taken from."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket(
    "OSB-117", "Staged lookup audit",
    limits=(LIMIT, "The lookup files of these cases have depmod's format, but were not written by depmod. The image build "
            "audits the ones that depmod wrote."))
CHOSEN = ("cdrom", "sr_mod", "isofs")


def staged(lab, lookup):
    """Three modules in a tree of their own, with these lookup files."""
    files = {lab.base + lab.tree.files[name]: lab.files[lab.base + lab.tree.files[name]] for name in CHOSEN}
    return modules.audit_lookup(modules.select_tree(files, files.__getitem__), lookup)


@ticket.reference("Make the lookup files for three staged modules.",
                  expected="Lookup results reference only available staged objects.",
                  require={"audit": {"modules": 3, "aliases": 3, "symbols": 0}, "discDriver": ["sr_mod"]}, inputs=INPUTS)
def new_lookup(work):
    lab = open_lab(work)
    lookup = lab.lookup(CHOSEN)
    aliases = modules.read_index(lookup["modules.alias.bin"])
    return {"audit": staged(lab, lookup), "discDriver": modules.find_driver(aliases, "scsi:t-0x05"),
            "dependencies": modules.read_index(lookup["modules.dep.bin"]), "aliases": aliases}


@ticket.contrasting("Reuse the lookup files of the full tree.", expected="Detect stale paths before packing.",
                    require={"codes": ["stale-lookup"], "strangers": 13}, inputs=INPUTS)
def reused_lookup(work):
    lab = open_lab(work)
    refused = evidence.refusals(lambda: staged(lab, lab.lookup(lab.tree.files)))
    return {"codes": sorted({item["code"] for item in refused}), "strangers": len({item["subject"] for item in refused}),
            "refused": refused}
