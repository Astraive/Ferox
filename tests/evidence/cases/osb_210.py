"""OSB-210: finishing a root a second time changes nothing, and a changed package file is never made to look finished."""
import os
import tempfile
from pathlib import Path

import evidence
from ferox_image import inventory

ticket = evidence.Ticket(
    "OSB-210", "Second-pass normalization report",
    limits=("Three small files. A build takes the whole inventory of the real root again after it was finished and packed, and "
            "compares every path.",))
EPOCH = 1_767_312_000
FIXTURE = "image/inputs.json"  # any committed file: the tree is made by the case


def root(directory: str) -> tuple[Path, dict]:
    """A file of a package with its own time, and two that the build made."""
    tree = Path(directory)
    (tree / "usr/bin").mkdir(parents=True)
    (tree / "usr/bin/tool").write_text("packaged\n")
    os.utime(tree / "usr/bin/tool", (EPOCH - 500, EPOCH - 500))
    (tree / "usr/cache").write_text("made by a hook\n")
    rows = inventory.take(tree)
    return tree, {"usr/bin/tool": rows["usr/bin/tool"]}


def finish(tree, declared) -> inventory.Inventory:
    rows = inventory.take(tree)
    return inventory.finish(tree, EPOCH, rows, inventory.package_deltas(declared, rows))


@ticket.reference("Finish an approved tree twice.", expected="Root inventory and metadata remain unchanged on the second pass.",
                  require={"changedBefore": 4, "changedAfterFirst": 0, "identical": True}, inputs=(FIXTURE,))
def twice(work):
    with tempfile.TemporaryDirectory() as scratch:
        tree, declared = root(scratch)
        before = len(inventory.late(inventory.take(tree), EPOCH))
        first = finish(tree, declared)
        left = len(inventory.late(inventory.take(tree), EPOCH))
        second = finish(tree, declared)
        return {"changedBefore": before, "changedAfterFirst": left,
                "identical": inventory.encode(first) == inventory.encode(second) == inventory.encode(inventory.take(tree)),
                "times": {name: row["time"] - EPOCH for name, row in second.items()}}


@ticket.contrasting(
    "Change the packaged file between two passes.", expected="Surface the input drift without rewriting package data.",
    require={"refused": [["package-delta", "usr/bin/tool", ["digest", "time"]]], "contentKept": True,
             "timeKept": True}, inputs=(FIXTURE,))
def drift(work):
    with tempfile.TemporaryDirectory() as scratch:
        tree, declared = root(scratch)
        finish(tree, declared)
        (tree / "usr/bin/tool").write_text("changed\n")
        changed = (tree / "usr/bin/tool").stat().st_mtime_ns
        refused = evidence.refusals(lambda: finish(tree, declared))
        return {"refused": [[item["code"], item["subject"], sorted(item["related"])] for item in refused],
                "contentKept": (tree / "usr/bin/tool").read_text() == "changed\n",
                "timeKept": (tree / "usr/bin/tool").stat().st_mtime_ns == changed}
