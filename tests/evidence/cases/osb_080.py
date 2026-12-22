"""OSB-080: a patch comes after the patches it needs."""
import evidence
from ferox_image.kernel_patches import decode_series

ticket = evidence.Ticket(
    "OSB-080", "Series ordering diagnostic",
    limits=("The patches are made up. The order is checked as it is declared; it is never changed to fit.",))
SERIES = "tests/evidence/fixtures/kernel-patches/series.json"


@ticket.reference("Read two dependent patches in their declared order.",
                  expected="Resolve the earlier prerequisite by stable ID.",
                  require={"example-early": {"position": 1, "needs": {"example-timeout": 0}}}, inputs=(SERIES,))
def declared_order(work):
    patches = decode_series((work / "series.json").read_bytes()).patches
    position = {patch.id: number for number, patch in enumerate(patches)}
    return {patch.id: {"position": position[patch.id], "needs": {name: position[name] for name in patch.requires}}
            for patch in patches}


@ticket.contrasting("Swap the two patches and keep the dependency.",
                    expected="Reject the order and name the unsatisfied edge.",
                    require={"refused": [{"code": "unsatisfied-prerequisite", "path": "/patches/0/requires",
                                          "subject": "example-early",
                                          "related": ["example-timeout", "/patches/1"]}]}, inputs=(SERIES,))
def reversed_order(work):
    def swap(value):
        patches = value["patches"]
        patches[0], patches[1] = patches[1], patches[0]

    data = evidence.changed(work / "series.json", "reversed.json", swap)
    return {"refused": evidence.refusals(lambda: decode_series(data))}
