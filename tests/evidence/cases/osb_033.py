"""OSB-033: a native root belongs to one base, and packages of another root do not enter it."""
import evidence
from ferox_image import lock, roots, targets

ticket = evidence.Ticket(
    "OSB-033", "Base compatibility fixture",
    limits=("The roots hold package records only, no programs.",
            "A pacman root of another distribution with the same names and versions would not be noticed here. The "
            "build checks the bytes and signatures of its packages."))
INPUTS = ("image/targets.json", "tests/evidence/fixtures/image-target")


def load(work):
    return (targets.decode((work / "targets.json").read_bytes()),
            lock.decode((work / "image-target/inputs.lock.json").read_bytes()), "image")


def offer(work, foreign: str) -> dict:
    """Try to take the package "leaf" from another root, and see whether that root or the native one changed."""
    before = evidence.digests(work)
    refused = evidence.refusals(lambda: roots.include(*load(work), work / "image-target" / foreign, "leaf"))
    return {"refused": refused, "rootsChanged": before != evidence.digests(work)}


@ticket.reference("Resolve a root whose package format and versions are those of the locked base.",
                  expected="The plan points to the native namespace of the base.",
                  require={"namespace": "arch:image", "packageFormat": "pacman", "locked": 4, "notInLock": []},
                  inputs=INPUTS)
def native_root(work):
    return roots.bind(*load(work), work / "image-target/native-root")


@ticket.contrasting("Offer leaf from a Debian root: same architecture, name and version. Then from an Arch root of "
                    "another day.",
                    expected="Neither may enter the native root, and no root is changed.",
                    require={
                        "debian": {"refused": [{"code": "foreign-root", "path": "/root", "subject": "leaf",
                                                "related": []}], "rootsChanged": False},
                        "otherSnapshot": {"refused": [{"code": "foreign-base", "path": "/root", "subject": "leaf",
                                                       "related": ["image:core/leaf"]}], "rootsChanged": False},
                    }, inputs=INPUTS)
def foreign_roots(work):
    return {"debian": offer(work, "debian-root"), "otherSnapshot": offer(work, "other-snapshot-root")}
