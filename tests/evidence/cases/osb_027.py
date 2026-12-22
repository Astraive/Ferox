"""OSB-027: every dependency reference stays inside the locked set."""
import evidence
from ferox_image.lock import closure, decode

ticket = evidence.Ticket(
    "OSB-027", "Closure diagnostic graph",
    limits=("References are the names pacman resolved earlier. Version constraints are not evaluated again.",))
LOCK = "tests/evidence/fixtures/input-lock.json"


@ticket.reference("Resolve a diamond of native prerequisites against one snapshot.",
                  expected="The shared leaf occurs once in the prerequisite set.",
                  require={"leafCount": 1, "graph": {"app": ["left", "right"], "leaf": [], "left": ["leaf"],
                                                     "right": ["leaf"]}}, inputs=(LOCK,))
def diamond(work):
    packages = closure(decode((work / "input-lock.json").read_bytes()), "image")
    return {"graph": {package.name: package.requires for package in packages},
            "set": [package.key for package in packages],
            "leafCount": sum(package.name == "leaf" for package in packages)}


@ticket.contrasting("Remove the shared leaf.",
                    expected="Report both requesting packages and the missing identity.",
                    require={"refused": [{"code": "missing-package", "path": "/packages/4/requires",
                                          "subject": "image:leaf",
                                          "related": ["image:core/left", "image:extra/right"]}]}, inputs=(LOCK,))
def missing_leaf(work):
    data = evidence.changed(work / "input-lock.json", "no-leaf.json", lambda lock: lock["packages"].pop(4))
    return {"refused": evidence.refusals(lambda: decode(data))}
