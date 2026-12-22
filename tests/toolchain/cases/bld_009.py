"""BLD-009: the packed root is the planned one, path by path, and packing it again gives the same bytes."""
import shutil

import evidence
from ferox_image import contents, inventory, staging
from small_medium import EPOCH, FIXTURE, SESSION, checkout, options, owners, pack, unpack

ticket = evidence.Ticket(
    "BLD-009", "Root payload reconciliation",
    limits=("Three small files stand for the root. scripts/build-iso.sh unpacks the real payload of every build and compares "
            "all of its paths in the same way.",))
LAYOUT = "image/media-layout.json"


@ticket.reference("Prepare and pack one root twice in fresh directories, with the options of the image profile.",
                  expected="Both match on content and metadata, and the payload has its declared inventory and packing.",
                  require={"sameBytes": True, "sameInventory": True, "problems": [], "packing": ["zstd", 1048576],
                           "planned": ["zstd", 1048576]}, inputs=(FIXTURE, SESSION, LAYOUT))
def packed_twice(work):
    digests, rows = [], []
    for number, when in enumerate((EPOCH + 100, EPOCH + 90_000)):
        root = work / f"root-{number}"
        staging.place(checkout(work, f"checkout-{number}", when=when), root, owners(work).numbers("root:root"), EPOCH)
        digests.append(pack(root, work / "packed"))
        header = contents.packed_root(work / "packed", {"start": 0, "bytes": (work / "packed").stat().st_size})
        rows.append(unpack(work / "packed", work / "unpacked"))
        (work / "packed").unlink()
    planned = contents.read_layout((work / "media-layout.json").read_bytes())["root"]
    return {"sameBytes": digests[0] == digests[1], "sameInventory": rows[0] == rows[1],
            "problems": [str(item) for item in contents.reconcile(inventory.take(work / "root-0"), rows[0])],
            "packing": [header["compression"], header["blockSize"]], "planned": [planned["compression"], planned["blockSize"]],
            "options": options(), "identity": inventory.identity(rows[0])}


@ticket.contrasting("Drop one path before packing, and add another.",
                    expected="Inventory reconciliation fails and names both.",
                    require={"problems": [["dropped-path", "etc/hostname"], ["unexpected-path", "etc/surprise"]]}, inputs=(FIXTURE, SESSION))
def dropped_and_added(work):
    root = work / "root"
    staging.place(work / "small-medium/profile", root, (0, 0), EPOCH)
    planned = inventory.take(root)
    (root / "etc/hostname").unlink()
    shutil.copyfile(root / "usr/bin/tool", root / "etc/surprise")
    pack(root, work / "packed")
    packed = unpack(work / "packed", work / "unpacked")
    (work / "packed").unlink()
    return {"problems": [[item.code, item.subject] for item in contents.reconcile(planned, packed)
                         if item.code != "changed-path"],
            "alsoReported": [item.subject for item in contents.reconcile(planned, packed) if item.code == "changed-path"]}
