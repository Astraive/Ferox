"""OSB-029: only declared spellings of an architecture are resolved."""
import evidence
from ferox_image import lock, targets

ticket = evidence.Ticket(
    "OSB-029", "Architecture name map",
    limits=("One alias is declared. The map says nothing about other machines.",))
POLICY = "image/targets.json"
FIXTURE = "tests/evidence/fixtures/image-target"


def resolve(work, name: str) -> dict:
    """Plan for this name. The number of packages selected shows whether anything was asked for."""
    policy = targets.decode((work / "targets.json").read_bytes())
    planned = []
    refused = evidence.refusals(lambda: planned.append(targets.plan(
        policy, (targets.Request(name, "x86_64", "bios"),),
        lock.decode((work / "image-target/inputs.lock.json").read_bytes()), work / "image-target/profile")))
    rows = [row for plan in planned for row in plan["rows"]]
    return {"names": [row["architecture"] for row in rows], "refused": refused,
            "packagesSelected": [key for row in rows for key in row["packages"]], "map": policy.architectures}


@ticket.reference("Plan for amd64, a declared alias of x86_64.",
                  expected="The original and the resolved name are both recorded.",
                  require={"names": [{"original": "amd64", "resolved": "x86_64"}], "refused": []},
                  inputs=(POLICY, FIXTURE))
def declared_alias(work):
    return resolve(work, "amd64")


@ticket.contrasting("Plan for x64, which is a common name for the same architecture, but not declared.",
                    expected="The architecture is unknown, and no package is selected.",
                    require={"names": [], "packagesSelected": [],
                             "refused": [{"code": "unknown-architecture", "path": "/architecture", "subject": "x64",
                                          "related": []}]},
                    inputs=(POLICY, FIXTURE))
def undeclared_alias(work):
    return resolve(work, "x64")
