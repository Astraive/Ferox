"""OSB-223: no two parts of the medium want the same bytes."""
import evidence
from ferox_image.medium import MIB, check_extents, plan_extents

ticket = evidence.Ticket(
    "OSB-223", "Media extent map", limits=
    ("Made-up sizes. A build plans with the real ones and the size that xorriso announces, before it writes, and then compares the partition "
     "and every file of the finished medium with that plan.",))
FIXTURE = "image/media-layout.json"
SECTOR = 2048


@ticket.reference(
    "Plan a medium from the sizes of its files and of its EFI partition, with one image that the boot catalog shares with a file.",
    expected="Each required region has an unambiguous owner or reviewed shared extent.", require={
        "regions": [["boot code and partition table", 0, 32768], ["files", 32768, 32768 + 3_002_368],
                    ["EFI system partition", 6 * MIB, 8 * MIB], ["second partition table", 8 * MIB, 4112 * SECTOR]],
        "shared": ["loader", "bios boot image"]
    }, inputs=(FIXTURE,))
def planned(work):
    rows = plan_extents({"/root": 3_000_000, "/loader": 1500}, 2 * MIB, 4112)
    file = {"owner": "loader", "start": 40960, "end": 42460}
    image = {"owner": "bios boot image", "start": 40960, "end": 40960 + 2048}
    shared = check_extents([file, image], 8 * MIB,
                           {frozenset(("loader", "bios boot image")): "the catalog names the start of the file"})
    return {
        "regions": [[row["owner"], row["start"], row["end"]] for row in rows], "shared": sorted((row["owner"] for row in shared),
                                                                                                reverse=True)
    }


@ticket.contrasting(
    "Let the files reach into the partition, by a size that leaves no room, and let two unrelated regions overlap.",
    expected="Report the exact conflicting range before writing the image.", require={
        "plan": [["overlapping-extents", ["files", str(3 * MIB), str(3 * MIB + 32768)]]],
        "synthetic": [["overlapping-extents", ["first", "5000",
                                               "6000"]]], "outside": [["incomplete-extent", ["8000", "12000", "10000"]]]
    }, inputs=(FIXTURE,))
def overlap(work):
    def named(action):
        return [[item["code"], list(item["related"])] for item in evidence.refusals(action)]

    return {
        "plan": named(lambda: plan_extents({"/root": 3 * MIB}, 2 * MIB, (5 * MIB) // SECTOR + 16)),
        "synthetic": named(lambda: check_extents([{"owner": "first", "start": 0, "end": 6000},
                                                  {"owner": "second", "start": 5000, "end": 7000}], 10000)),
        "outside": named(lambda: check_extents([{"owner": "last", "start": 8000, "end": 12000}], 10000))
    }
