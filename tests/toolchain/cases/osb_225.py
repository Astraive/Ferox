"""OSB-225: the finished medium, read by another program than the one that wrote it."""
import os
import subprocess

import evidence
from ferox_image import iso_layout, medium as plans
from small_medium import FIXTURE, planned_medium

ticket = evidence.Ticket(
    "OSB-225", "Authored media read-back", limits=
    ("Written by xorriso, read by Ferox's own reader and by bsdtar. The kernel's reader opens the real medium in the tests with a virtual "
     "machine.",))


@ticket.reference(
    "Compare the tree, the places and the digests of the finished medium with the plan, and let bsdtar list and read it too.",
    expected="Every required file is readable at its declared identity.",
    require={"differences": [], "secondReader": True, "readable": 4}, inputs=(FIXTURE,))
def second_reader(work):
    def compare(iso, plan, tree, image):
        differences = evidence.refusals(lambda: (plans.compare_index(plan["index"], iso, plans.tree(tree), image),
                                                 plans.compare_extents(plan["regions"], plans.extents(iso))))
        listed = subprocess.run(["bsdtar", "--list", "--file", iso], check=True, capture_output=True, text=True).stdout.split()
        same = {f"/{name}" for name in listed if not name.endswith("/")} - {"/."} == set(iso_layout.files(iso)[0]) | (
            {f"/{name}" for name in listed if (tree / name).is_dir()} - {"/."})
        read = [
            name for name in plan["index"]["files"]
            if "isolinux" not in name and subprocess.run(["bsdtar", "--extract", "--to-stdout", "--file", iso,
                                                          name.lstrip("/")], check=True, capture_output=True).stdout == (
                                                              tree / name[1:]).read_bytes()
        ]
        return {"differences": differences, "secondReader": same, "readable": len(read), "names": sorted(listed)}
    return planned_medium(work, compare)


@ticket.contrasting("Clip the last half of the EFI partition from a copy. Its catalog and its files can still be read.",
                    expected="Report the incomplete extent even if the catalog is readable.",
                    require={"catalog": ["bios", "uefi"], "refused": [["incomplete-extent",
                                                                       "EFI system partition"]]}, inputs=(FIXTURE,))
def clipped(work):
    def clip(iso, plan, tree, image):
        end = next(row["end"] for row in plan["regions"] if row["owner"] == "EFI system partition")
        os.truncate(iso, end - image.stat().st_size // 2)
        layout = iso_layout.inspect(iso)
        # The catalog names the same bytes as the partition table, so both are told to be cut off.
        refused = [[item["code"], item["subject"]] for item in evidence.refusals(lambda: plans.extents(iso))
                   if item["subject"] != "uefi boot image"]
        return {
            "catalog": [entry["platform"] for entry in layout["catalog"]], "files": len(iso_layout.files(iso)[0]),
            "refused": refused
        }
    return planned_medium(work, clip)
