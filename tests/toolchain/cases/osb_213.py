"""OSB-213: the writer gets exactly the frozen root, and a change after that voids the result."""
import shutil

import evidence
from ferox_image import contents, inventory, packing, staging
from small_medium import EPOCH, FIXTURE, pack, unpack

ticket = evidence.Ticket(
    "OSB-213", "Payload generation log",
    limits=("Three small files. A build keeps the log of its real root in its receipt, with 50,000 paths.",))


def generate(work, change=lambda root: None) -> dict:
    root = work / "root"
    staging.place(work / "small-medium/profile", root, (0, 0), EPOCH)
    frozen = inventory.finish(root, EPOCH, inventory.take(root))
    change(root)
    pack(root, work / "packed")
    header = contents.packed_root(work / "packed", {"start": 0, "bytes": (work / "packed").stat().st_size})
    packed, after = unpack(work / "packed", work / "unpacked"), inventory.take(root)
    shutil.rmtree(root)
    (work / "packed").unlink()
    result = {"entries": len(packed), "paths": sorted(packed)}
    result["refused"] = [[item["code"], item["subject"]] for item in evidence.refusals(
        lambda: result.update(log=packing.generation(frozen, after, packed, header, {"fingerprint": "of OSB-212"}, {})))]
    return result


@ticket.reference("Freeze the inventory of a finished root, and pack it.", expected="Every intended entry is represented once.",
                  require={"refused": [], "entries": 6, "counts": [6, 6], "sameInventory": True}, inputs=(FIXTURE,))
def frozen_root(work):
    result = generate(work)
    log = result.get("log", {})
    return {**result, "counts": [log.get("paths"), log.get("objects")], "sameInventory": log.get("frozen") == log.get("readBack")}


@ticket.contrasting("Change a file between the freeze and the packing.",
                    expected="Invalidate the packing result and require reconciliation.",
                    require={"refused": [["changed-after-review", "etc/hostname"]], "hasLog": False}, inputs=(FIXTURE,))
def changed_after_freeze(work):
    result = generate(work, lambda root: (root / "etc/hostname").write_text("other\n"))
    return {**result, "hasLog": "log" in result}
