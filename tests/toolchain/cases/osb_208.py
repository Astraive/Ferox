"""OSB-208: two names of one file stay one file, from the staged root through the packed one."""
import os
import shutil

import evidence
from ferox_image import contents, inventory
from small_medium import EPOCH, FIXTURE, pack, unpack

ticket = evidence.Ticket(
    "OSB-208", "Link topology witness",
    limits=("Three small files. Every build compares the names of each file of the real root in the same way, before it is packed and in the unpacked "
            "result.",))
NAMES = ("tool", "tool-again", "copy")


def tree(work, linked: bool):
    root = work / "root"
    root.mkdir()
    (root / "tool").write_text("the same bytes\n")
    if linked:
        (root / "tool-again").hardlink_to(root / "tool")
    else:
        shutil.copyfile(root / "tool", root / "tool-again")
    shutil.copyfile(root / "tool", root / "copy")
    for path in (*root.iterdir(), root):
        path.chmod(0o755)
        os.utime(path, (EPOCH, EPOCH))
    return root


def groups(rows) -> list[list[str]]:
    found: dict[str, list[str]] = {}
    for name in NAMES:
        found.setdefault(rows[name].get("sameFileAs", name), []).append(name)
    return sorted(sorted(group) for group in found.values())


@ticket.reference("Stage two linked names and an equal file of its own, pack them and unpack them again.",
                  expected="Only the original pair shares an object.",
                  require={"staged": [["copy"], ["tool", "tool-again"]], "packed": [["copy"], ["tool", "tool-again"]], "oneDigest": True, "problems": [],
                           "objects": 3}, inputs=(FIXTURE,))
def linked_pair(work):
    root = tree(work, linked=True)
    staged = inventory.take(root)
    pack(root, work / "packed")
    header = contents.packed_root(work / "packed", {"start": 0, "bytes": (work / "packed").stat().st_size})
    rows = unpack(work / "packed", work / "unpacked")
    shutil.rmtree(root)
    (work / "packed").unlink()
    return {"staged": groups(staged), "packed": groups(rows), "oneDigest": len({rows[name]["digest"] for name in NAMES}) == 1,
            "problems": [str(item) for item in contents.reconcile(staged, rows)], "objects": header["inodes"]}


@ticket.contrasting("Replace the pair with two separate copies after the inventory was taken.",
                    expected="Detect topology drift even when content digests match.",
                    require={"differences": [["tool-again", "metadata", ["sameFileAs"]]], "sameDigests": True}, inputs=(FIXTURE,))
def separate_copies(work):
    root = tree(work, linked=True)
    before = inventory.take(root)
    shutil.rmtree(root)
    root = tree(work, linked=False)
    after = inventory.take(root)
    shutil.rmtree(root)
    return {"differences": [[row["path"], row["kind"], sorted(row["fields"])] for row in inventory.differences(before, after)],
            "sameDigests": all(before[name]["digest"] == after[name]["digest"] for name in NAMES)}
