"""OSB-209: a file keeps its capability on the way into the packed root, and a way that loses it is refused."""
import os
import shutil

import evidence
from ferox_image import archivers, contents, inventory, root_files, root_ledger
from small_medium import EPOCH, FIXTURE, pack, unpack

REVIEW = "image/root-files.json"
ticket = evidence.Ticket(
    "OSB-209", "Attribute round-trip record", limits=
    ("One neutral file that nothing starts. The approved value is the one of newuidmap in image/root-files.json; every build compares all "
     "attributes of the real root with that list, and of the unpacked result with the root.",))
NAME = "usr/bin/newuidmap"


def staged(work):
    values = root_files.decode((work / "root-files.json").read_bytes())["attributes"][NAME]["values"]
    root = work / "root"
    (root / "usr/bin").mkdir(parents=True)
    (root / NAME).write_text("not a program\n")
    for name, value in values.items():
        os.setxattr(root / NAME, name, bytes.fromhex(value))
    for path in (root / NAME, root / "usr/bin", root / "usr", root):
        os.utime(path, (EPOCH, EPOCH))
    return root, {NAME: values}


@ticket.reference(
    "Give a neutral file the approved attribute, pack it and unpack it again.",
    expected="Retain the exact approved attribute and value.", require={
        "staged": [], "packed": [], "value": {"security.capability": "0100000280000000000000000000000000000000"}, "problems": []
    }, inputs=(FIXTURE, REVIEW))
def round_trip(work):
    root, approved = staged(work)
    before = inventory.take(root)
    pack(root, work / "packed")
    after = unpack(work / "packed", work / "unpacked")
    shutil.rmtree(root)
    (work / "packed").unlink()
    return {
        "staged": [str(item) for item in root_ledger.check_attributes(before, approved)],
        "packed": [str(item) for item in root_ledger.check_attributes(after, approved)], "value": after[NAME].get("attributes"),
        "problems": [str(item) for item in contents.reconcile(before, after)]
    }


@ticket.contrasting("Pack the same file with a writer that is told to store no attributes, and try such a way before a build.",
                    expected="Fail that staging route rather than dropping required metadata.",
                    require={"problems": [["changed-path", NAME]], "attributes": [["attribute-delta", NAME]],
                             "probe": [["capability-missing", "mksquashfs-without"]]}, inputs=(FIXTURE, REVIEW))
def lossy_writer(work):
    root, approved = staged(work)
    before = inventory.take(root)
    pack(root, work / "packed", extra=("-no-xattrs",))
    after = unpack(work / "packed", work / "unpacked")
    shutil.rmtree(root)
    (work / "packed").unlink()
    way = archivers.BUILD_MODES["mksquashfs"]
    lossy = archivers.Mode((*way.pack, "-no-xattrs"), way.unpack)
    return {
        "problems": [[item.code, item.subject] for item in contents.reconcile(before, after)],
        "attributes": [[item.code, item.subject] for item in root_ledger.check_attributes(after, approved)],
        "probe": [[item["code"], item["subject"]]
                  for item in evidence.refusals(lambda: archivers.probe({"mksquashfs-without": lossy}))]
    }
