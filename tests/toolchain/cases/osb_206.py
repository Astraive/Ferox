"""OSB-206: the caller's umask changes no mode, and a changed package file is reported."""
from pathlib import Path
import os
import subprocess

import evidence
from ferox_image import inventory, staging
from small_medium import EPOCH, FIXTURE, SESSION, checkout, owners

ticket = evidence.Ticket(
    "OSB-206", "File mode comparison",
    limits=("The package is the pinned util-linux of the build root. The build compares every packaged file of the image in "
            "the same way.",))


@ticket.reference("Place one profile with the masks 022, 027 and 077, from checkouts that were made with them.",
                  expected="Effective generated permissions remain identical.",
                  require={"modes": [[["0644", 1], ["0755", 5], ["0777", 1]]] * 3}, inputs=(FIXTURE, SESSION))
def three_masks(work):
    modes = []
    for mask in (0o022, 0o027, 0o077):
        source = checkout(work, f"checkout-{mask:o}", mask=mask)
        before = os.umask(mask)
        try:
            staging.place(source, work / f"placed-{mask:o}", owners(work).numbers("root:root"), EPOCH)
        finally:
            os.umask(before)
        found = [row["mode"] for row in inventory.take(work / f"placed-{mask:o}").values()]
        modes.append([[mode, found.count(mode)] for mode in sorted(set(found))])
    return {"modes": modes}


@ticket.contrasting("Take the set-user-ID bit from one file of a package, and leave another as it is.",
                    expected="Report the package delta instead of silently normalizing it away.",
                    require={"unchanged": [], "changed": [{"code": "package-delta", "path": "/usr/bin/su", "subject": "usr/bin/su",
                                                           "related": ["mode"]}]}, inputs=(FIXTURE,))
def package_file(work):
    record = next(Path("/var/lib/pacman/local").glob("util-linux-[0-9]*/mtree"))
    declared = {name: row for name, row in inventory.parse_mtree(record.read_bytes()).items()
                if name in ("usr/bin/su", "usr/bin/lsblk")}
    tree = work / "tree"
    (tree / "usr/bin").mkdir(parents=True)
    subprocess.run(["cp", "--archive", *(f"/{name}" for name in declared), tree / "usr/bin"], check=True)
    result = {"unchanged": deltas(declared, tree)}
    (tree / "usr/bin/su").chmod(0o755)
    result["changed"] = deltas(declared, tree)
    result["declaredMode"] = declared["usr/bin/su"]["mode"]
    for path in (tree / "usr/bin").iterdir():  # the package's bytes do not belong in the record
        path.unlink()
    return result


def deltas(declared, tree) -> list[dict]:
    return [{"code": item.code, "path": item.path, "subject": item.subject, "related": list(item.related)}
            for item in inventory.package_deltas(declared, inventory.take(tree))]
