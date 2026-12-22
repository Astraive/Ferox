"""OSB-116: companions of a module that are nice to have."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket(
    "OSB-116", "Module ordering rationale", limits=(LIMIT, "No early module of the reviewed kernel names a companion."))


@ticket.reference("Resolve a driver that needs one module and names two companions.",
                  expected="Keep mandatory and optional dependencies separate.",
                  require={"closure": ["example_bus", "example_disk"], "mandatory": ["example-bus"],
                           "tune": {"order": "pre", "present": True}}, inputs=INPUTS)
def companions_apart(work):
    lab = open_lab(work)
    needs = modules.closure(lab.tree, ["example_disk"])
    row = modules.companions(lab.tree, needs)["example_disk"]
    return {"closure": needs.names, "mandatory": row["mandatory"], "tune": row["optional"]["example_tune"], "row": row}


@ticket.contrasting("Leave the first companion out as well.",
                    expected="Document reduced functionality without inventing a missing hard dependency.",
                    require={"closure": ["example_bus", "example_disk"], "refused": [], "optional": {
                        name: {"order": order, "present": False, "effect": f"example_disk works without what {name} adds"}
                        for name, order in (("example_tune", "pre"), ("example_led", "post"))}}, inputs=INPUTS)
def absent_companions(work):
    lab = open_lab(work)
    del lab.files[lab.base + "kernel/example/example-tune.ko.zst"]
    needs = modules.closure(lab.tree, ["example_disk"])
    return {"closure": needs.names, "refused": evidence.refusals(lambda: modules.closure(lab.tree, ["example_disk"])),
            "optional": modules.companions(lab.tree, needs)["example_disk"]["optional"]}
