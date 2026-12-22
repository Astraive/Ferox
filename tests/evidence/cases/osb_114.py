"""OSB-114: built in, a module, or not there."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket("OSB-114", "Built-in resolution cases", limits=(LIMIT,))


def without_modules(work):
    lab = open_lab(work)
    files = {name: data for name, data in lab.files.items() if not name.endswith(".ko.zst")}
    return modules.select_tree(files, files.__getitem__, lab.build)


@ticket.reference("Look up the AHCI driver in the built-in list, with no module file at all.",
                  expected="Recognize the documented built-in capability.",
                  require={"moduleFiles": 0, "ahci": "built in", "aliases": ["pci:v*d*sv*sd*bc01sc06i01*"]}, inputs=INPUTS)
def built_in_driver(work):
    tree = without_modules(work)
    return {"moduleFiles": len(tree.files), "ahci": modules.provider(tree, "ahci"), "aliases": tree.aliases("ahci")}


@ticket.contrasting("Look up a driver that is in neither inventory.",
                    expected="Report missing support rather than interpreting emptiness as success.",
                    require={"refused": [{"code": "missing-support", "path": "/ata_piix", "subject": "ata_piix",
                                          "related": []}]}, inputs=INPUTS)
def absent_from_both(work):
    tree = without_modules(work)
    return {"refused": evidence.refusals(lambda: modules.provider(tree, "ata_piix"))}
