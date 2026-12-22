"""OSB-052: a file that only the build needs is noticed when it gets into the image."""
import shutil

import evidence
from lab import FIXTURE, Lab
from review import REVIEWS, TOOL, ledger, reviewed_lock
from ferox_image.archives import opened
from ferox_image.ledger import root_inventory

ticket = evidence.Ticket(
    "OSB-052", "Redistribution delta",
    limits=("The root holds the files of the four made-up image packages. A real root also has files that hooks and "
            "the build make; the ledger lists each as unowned until it gets a disposition.",))


def make_root(lab, lock):
    """Unpack the image's packages, without pacman's own data."""
    lab.fill()
    root = lab.stores / "root"
    for package in lock.packages:
        if package.target == "image":
            with opened(lab.file(package.key)) as archive:
                for member in archive:
                    if not member.name.startswith("."):
                        target = root / member.name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(archive.extractfile(member).read())
    return root


@ticket.reference("Compare the build's tools with the files of the finished root.",
                  expected="Every shipped file has the disposition of an image component.",
                  require={"files": 9, "dispositions": {"eligible": 9}, "new": [], "buildOnlyOwners": []},
                  inputs=(FIXTURE, REVIEWS))
def every_file(work):
    with Lab(work) as lab:
        lock = reviewed_lock(lab, "reviewed.lock.json")
        root = ledger(lab, "ledger.json", lock, shipped=root_inventory(make_root(lab, lock)))["root"]
    return root | {"buildOnlyOwners": [key for key in root["components"] if key.startswith("build:")]}


@ticket.contrasting("Copy a helper of a build tool into the root, under another name.",
                    expected="A newly distributed component that needs review.",
                    require={"new": [{"path": "usr/bin/helper", "reason": "build-only-file", "component": TOOL}],
                             "dispositions": {"eligible": 9}, "openItems": 1}, inputs=(FIXTURE, REVIEWS))
def copied_helper(work):
    with Lab(work) as lab:
        lock = reviewed_lock(lab, "reviewed.lock.json")
        root = make_root(lab, lock)
        with opened(lab.file(TOOL)) as archive:
            for member in archive:
                if member.name == "usr/bin/tool-helper":
                    with (root / "usr/bin/helper").open("wb") as output:
                        shutil.copyfileobj(archive.extractfile(member), output)
        result = ledger(lab, "ledger.json", lock, shipped=root_inventory(root))
    return {"files": result["root"]["files"], "dispositions": result["root"]["dispositions"],
            "new": [{key: item[key] for key in ("path", "reason", "component")} for item in result["root"]["new"]],
            "openItems": result["image"]["openItems"]}
