"""OSB-212: every setting of the writer of the packed root is named, also those that nobody gives."""
from pathlib import Path
import shutil
import subprocess

import evidence
from ferox_image import contents, packing, staging
from ferox_image.roots import read_desc
from small_medium import EPOCH, FIXTURE, options

POLICY = "image/packed-root.json"
ticket = evidence.Ticket(
    "OSB-212", "Packing option fingerprint", limits=
    ("Three small files. The build reads the superblock of the real root and the writer's own list of options in the same way, and its "
     "receipt has the result.",
     "That the order does not depend on the number of processors is shown by two builds with the same bytes, not here."))


KEPT = """
mksquashfs() { printf '%s\\0' "$@" >call.arguments; command mksquashfs "$@"; }
mksquashfs "$@"
"""


def called(work, extra: tuple[str, ...]) -> list[str]:
    """Pack the small root as a build does, where a function keeps the arguments. Returns the options that it kept."""
    (work / "airootfs.sfs").unlink(missing_ok=True)
    subprocess.run(["bash", "--norc", "-euc", KEPT, "bash", "root", "./airootfs.sfs", "-noappend", *options(), *extra], check=True, cwd=work,
                   env={"PATH": "/usr/bin:/bin", "SOURCE_DATE_EPOCH": str(EPOCH)}, stdout=subprocess.DEVNULL)
    return packing.call((work / "call.arguments").read_text())


def measured(work, extra: tuple[str, ...] = (), edit=lambda value: None) -> dict:
    policy = packing.decode(evidence.changed(work / "packed-root.json", "used.json", edit))
    root = work / "root"
    staging.place(work / "small-medium/profile", root, (0, 0), EPOCH)
    command, packed = called(work, extra), work / "airootfs.sfs"
    header = contents.packed_root(packed, {"start": 0, "bytes": packed.stat().st_size})
    shutil.rmtree(root)
    for path in (packed, work / "call.arguments"):
        path.unlink()
    said = subprocess.run(["mksquashfs", "-help-all"], capture_output=True, text=True, check=False)
    version = next(read_desc(path).version for path in Path("/var/lib/pacman/local").glob("squashfs-tools-*/desc"))
    result = {"options": len(packing.option_names(said.stdout + said.stderr))}
    result["refused"] = [[item["code"], item["subject"]]
                         for item in evidence.refusals(lambda: result.update(settings=packing.fingerprint(
                             policy, version, said.stdout + said.stderr, command, header)))]
    return result


@ticket.reference(
    "Compare the pinned writer's list of its options, the options of the profile and the superblock with the reviewed settings.",
    expected="The receipt names format revision, compression and ordering inputs.",
    require={"refused": [], "format": "squashfs 4.0", "compression": ["zstd", "15", "1M"], "order": "not set",
             "flags": 192}, inputs=(FIXTURE, POLICY))
def reviewed_settings(work):
    result = measured(work)
    settings = result.get("settings", {"superblock": {}, "options": {}})
    return {
        **result, "format": settings["superblock"].get("format"), "flags": settings["superblock"].get("flags"),
        "compression": [settings["options"].get(name) for name in ("-comp", "-Xcompression-level", "-b")],
        "order": settings["options"].get("-sort")
    }


@ticket.contrasting(
    "Take the default for tail ends out of the review, and in two more runs let the call have an option that the review has as a "
    "default. One of them leaves no trace in the superblock.",
    expected="Report the unresolved option before accepting reproducibility.", require={
        "unknownDefault": [["unresolved-option", "-tailends"]], "withoutEffect": [["unresolved-option", "-nopad"]], "givenDefault": [["unresolved-option", "-no-exports"],
                                                                                 ["other-packing", "flags"]]
    }, inputs=(FIXTURE, POLICY))
def unresolved_default(work):
    return {"unknownDefault": measured(work, edit=lambda value: value["writer"]["options"].pop("-tailends"))["refused"],
            "givenDefault": measured(work, ("-no-exports",))["refused"],
            "withoutEffect": measured(work, ("-nopad",))["refused"]}
