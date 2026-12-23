"""OSB-214: the packed root, unpacked by itself, against the reviewed inventory."""
import shutil
import subprocess

import evidence
from ferox_image import contents, inventory, staging
from small_medium import EPOCH, FIXTURE, pack, unpack

ticket = evidence.Ticket(
    "OSB-214", "Payload read-back diff", limits=
    ("Three small files and a link. The reader is unsquashfs, from the same source as the writer; the kernel's own reader is OSB-215.",
     ))


def staged(work):
    root = work / "root"
    staging.place(work / "small-medium/profile", root, (0, 0), EPOCH)
    (root / "usr/bin/again").symlink_to("tool")
    return root, inventory.finish(root, EPOCH, inventory.take(root))


def read_back(work, root) -> tuple[int, dict]:
    pack(root, work / "packed")
    status = subprocess.run(["unsquashfs", "-stat", work / "packed"], stdout=subprocess.DEVNULL, check=False).returncode
    rows = unpack(work / "packed", work / "unpacked")
    shutil.rmtree(root)
    (work / "packed").unlink()
    return status, rows


@ticket.reference("Unpack the packed root into a directory of its own, and compare content, owners and metadata.",
                  expected="Every path matches the reviewed root inventory.",
                  require={"differences": [], "paths": 7, "same": True}, inputs=(FIXTURE,))
def every_path(work):
    root, reviewed = staged(work)
    _, rows = read_back(work, root)
    return {
        "differences": inventory.differences(reviewed, rows), "paths": len(rows),
        "same": inventory.identity(rows) == inventory.identity(reviewed), "inventory": rows
    }


@ticket.contrasting("Drop the link from what is packed.", expected="Detect the lost entry despite successful decompression.",
                    require={"decompression": 0, "lost": [["dropped-path", "usr/bin/again"]]}, inputs=(FIXTURE,))
def lost_link(work):
    root, reviewed = staged(work)
    (root / "usr/bin/again").unlink()
    inventory.finish(root, EPOCH, inventory.take(root))
    status, rows = read_back(work, root)
    return {
        "decompression": status,
        "lost": [[item.code, item.subject] for item in contents.reconcile(reviewed, rows) if item.code != "changed-path"]
    }
