"""OSB-024: the order of rows does not count; the order of operations does."""
import evidence
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-024", "Paired canonicalization vectors",
    limits=("The patches are named by digest only. Nothing applies them.",))
LOCK = "tests/evidence/fixtures/input-lock.json"


def compare(work, name: str, edit) -> dict:
    before = decode((work / "input-lock.json").read_bytes())
    after = decode(evidence.changed(work / "input-lock.json", name, edit))
    return {"unchanged": before.identity == after.identity, "before": before.identity, "after": after.identity,
            "operations": [operation.id for operation in after.recipe.operations]}


@ticket.reference("Permute package rows and serialize the same ordered recipe.",
                  expected="The canonical digest is unchanged.",
                  require={"unchanged": True, "operations": ["rename-field", "use-renamed-field"]}, inputs=(LOCK,))
def permuted_packages(work):
    return compare(work, "permuted.json", lambda lock: lock["packages"].reverse())


@ticket.contrasting("Reverse two declared patch operations.",
                    expected="The digest changes because execution order matters.",
                    require={"unchanged": False, "operations": ["use-renamed-field", "rename-field"]}, inputs=(LOCK,))
def reversed_operations(work):
    return compare(work, "reversed.json", lambda lock: lock["recipe"]["operations"].reverse())
