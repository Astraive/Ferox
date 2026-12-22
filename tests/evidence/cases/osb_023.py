"""OSB-023: a package key holds its target and its repository."""
import evidence
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-023", "Duplicate-key diagnostic",
    limits=("The two roots are the build system and the image, which also take the package from different "
            "repositories. Within one root the same name from a second repository is refused as conflicting-name, "
            "because pacman can install only one package of a name.",))
LOCK = "tests/evidence/fixtures/input-lock.json"


@ticket.reference("Load equal names from two distinct approved roots.",
                  expected="Retain two distinct keys and origins.",
                  require={"keys": ["build:extra/leaf", "image:core/leaf"], "repositories": ["extra", "core"],
                           "distinctDigests": 2}, inputs=(LOCK,))
def equal_names(work):
    found = [package for package in decode((work / "input-lock.json").read_bytes()).packages if package.name == "leaf"]
    return {"keys": [package.key for package in found], "repositories": [package.repository for package in found],
            "versions": [package.version for package in found],
            "distinctDigests": len({package.digest for package in found})}


@ticket.contrasting("Repeat one key with a conflicting digest.",
                    expected="Identify both records without last-write-wins behavior.",
                    require={"accepted": False,
                             "refused": [{"code": "duplicate-identity", "path": "/packages/7",
                                          "subject": "image:core/leaf", "related": ["/packages/4"]}]}, inputs=(LOCK,))
def repeated_key(work):
    def repeat(lock):
        lock["packages"].append({**lock["packages"][4], "digest": "sha256:" + "0" * 64})

    data = evidence.changed(work / "input-lock.json", "repeated.json", repeat)
    accepted = []
    return {"refused": evidence.refusals(lambda: accepted.append(decode(data))), "accepted": bool(accepted)}
