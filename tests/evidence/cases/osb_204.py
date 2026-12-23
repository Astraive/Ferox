"""OSB-204: directories get their final time after everything in them is there."""
import os
import tempfile
from pathlib import Path

import evidence
from ferox_image import inventory

ticket = evidence.Ticket(
    "OSB-204", "Directory finalization diff",
    limits=("Six small files. The owners are left out of this record, because they are those of whoever runs it.",))
EPOCH = 1_767_312_000
OLD = EPOCH - 1000  # a file that came with a package keeps its time
FIXTURE = "image/inputs.json"  # any committed file: the tree is made by the case
NAMES = ("etc/hosts", "etc/conf.d/a", "etc/conf.d/b", "usr/lib/x", "usr/lib/y/z", "var/empty/keep")


def make(directory: Path, names) -> None:
    for number, name in enumerate(names):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
        os.utime(path, (OLD, OLD) if name == "etc/hosts" else (EPOCH + 100 + number, EPOCH + 100 + number))


def view(rows) -> dict:
    return {name: [row["type"], row["time"] - EPOCH] for name, row in rows.items()}


def finish(directory: Path) -> inventory.Inventory:
    return inventory.finish(directory, EPOCH, inventory.take(directory))


@ticket.reference("Fill one tree in two orders, and finish both.", expected="Final generated directory times match policy.",
                  require={"same": True, "directories": [0], "package": -1000, "asReported": True}, inputs=(FIXTURE,))
def two_orders(work):
    with tempfile.TemporaryDirectory() as scratch:
        results = []
        for number, names in enumerate((NAMES, NAMES[::-1])):
            make(Path(scratch, str(number)), names)
            results.append(finish(Path(scratch, str(number))))
        taken = [inventory.take(Path(scratch, str(number))) for number in range(2)]
    return {"same": view(taken[0]) == view(taken[1]), "directories": sorted({row["time"] - EPOCH for row in taken[0].values()
                                                                               if row["type"] == "directory"}),
            "package": taken[0]["etc/hosts"]["time"] - EPOCH, "asReported": results == taken, "tree": view(taken[0])}


@ticket.contrasting("Add a file to a finished directory.", expected="Detect the now-stale directory record.",
                    require={"differences": [["etc/conf.d", "metadata", ["time"]], ["etc/conf.d/late", "content", []]], "late": ["etc/conf.d", "etc/conf.d/late"]},
                    inputs=(FIXTURE,))
def late_file(work):
    with tempfile.TemporaryDirectory() as scratch:
        make(Path(scratch), NAMES)
        frozen = finish(Path(scratch))
        (Path(scratch) / "etc/conf.d/late").write_text("late")
        now = inventory.take(Path(scratch))
    return {"differences": [[row["path"], row["kind"], sorted(row.get("fields", []))] for row in inventory.differences(frozen, now)],
            "late": inventory.late(now, EPOCH)}
