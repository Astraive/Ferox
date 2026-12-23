"""OSB-224: one medium from the planned files, and none when an entry for a firmware is missing."""
import json
import shutil
import subprocess

import evidence
from ferox_image import iso_layout, medium as plans
from small_medium import FIXTURE, IDENTITY, planned_medium

ticket = evidence.Ticket(
    "OSB-224", "ISO authoring receipt", limits=
    ("Fillers stand for the loaders, the kernel and the EFI partition, so nothing here can start. A build does the same with the real files, "
     "and gives its result a name only after that.",
     "The end of the build is repeated here with its own programs, in its order, and with one filler in place of a whole result."))
FIRMWARE = ("bios", "uefi")
# The steps of scripts/build-iso.sh from the written medium to the name of the result. The last one is named by the case.
END = """
tool() { python3 -I -B "$repo/scripts/$1.py" "${@:2}"; }
tool image-medium finished "$iso" "$tree" --image "$image" --job "$job"
part="$(tool build-job staged "$output")"
cp -- "$iso" "$part/"
echo "the result may be promoted"
"""


def end_of_build(work, iso, plan, tree, image) -> dict:
    """What image-medium.py says about the medium, and whether the build would go on to its result."""
    job, places = work / "job", {"output": work / "result", "iso": iso, "tree": tree, "image": image}
    job.mkdir()
    (job / "medium.json").write_text(json.dumps({"assets": [], **plan}))
    (job / "identity.json").write_text(json.dumps({"identity": IDENTITY}))
    done = subprocess.run(["bash", "--norc", "-euo", "pipefail", "-c", END], capture_output=True, text=True, check=False, env={
        "PATH": "/usr/bin:/bin", "repo": str(evidence.ROOT), "job": str(job), **{name: str(path) for name, path in places.items()}})
    parts = list(work.glob(".result.part-*"))
    result = {
        "status": done.returncode, "said": [line.split(": ")[2] for line in done.stderr.splitlines() if line.startswith("ERROR")],
        "authoring": (job / "authoring.json").exists(), "staged": len(parts),
        "mayBePromoted": "the result may be promoted" in done.stdout}
    for path in (job, *parts):
        shutil.rmtree(path)
    return result


@ticket.reference(
    "Plan a small medium, write it with the arguments of the image build, and compare it with the plan.",
    expected="Produce a single image referencing the common payload.", require={
        "images": ["small.iso"], "roots": ["/small/x86_64/airootfs.sfs"],
        "transports": ["efi-system-partition", "el-torito-bios", "el-torito-uefi",
                       "mbr-boot-code"], "readers": {"iso9660": 8, "joliet": 8, "rockRidge": 8},
        "build": {"status": 0, "said": [], "authoring": True, "staged": 1, "mayBePromoted": True}
    }, inputs=(FIXTURE,))
def whole_medium(work):
    def compare(iso, plan, tree, image):
        entries = iso_layout.representation(iso_layout.inspect(iso), FIRMWARE)
        files = plans.compare_index(plan["index"], iso, plans.tree(tree), image)
        return {
            "images": sorted(path.name
                             for path in work.glob("*.iso")), "roots": [name for name in files if name.endswith(".sfs")],
            "transports": sorted(entries), "readers": plans.compare_names(plan["names"], iso),
            "build": end_of_build(work, iso, plan, tree, image), "regions": plans.compare_extents(plan["regions"], plans.extents(iso))["regions"], "payload": sorted(files)
        }
    return planned_medium(work, compare)


@ticket.contrasting(
    "Write it without the entry for UEFI in the boot catalog and without the partition.",
    expected="Withhold the incomplete result from candidate promotion.",
    require={"refused": [["missing-boot-entry", "el-torito-uefi"], ["missing-boot-entry", "efi-system-partition"]],
             "result": [], "build": {"status": 1, "said": ["missing-boot-entry"] * 2, "authoring": False, "staged": 0,
                                     "mayBePromoted": False}}, inputs=(FIXTURE,))
def without_uefi(work):
    def accept(iso, plan, tree, image):
        build = end_of_build(work, iso, plan, tree, image)
        refused = [[item["code"], item["subject"]]
                   for item in evidence.refusals(lambda: iso_layout.accept(iso, work / "result.iso", FIRMWARE))]
        return {"build": build, "refused": refused, "result": sorted(path.name for path in work.glob("*.iso"))}
    return planned_medium(work, accept, uefi=False)
