"""OSB-058: an archiver is asked by a round trip whether it keeps what a system image depends on."""
import dataclasses

import evidence
from ferox_image import archivers

ticket = evidence.Ticket(
    "OSB-058", "Archiver capability table",
    limits=("A sample of a few files on the runner's filesystem. Device nodes, access control lists and times below a "
            "second are not in it.",
            "The options are those of the build, except compression levels."))
PINS = "image/inputs.json"  # names the snapshot that the archivers come from


def table(modes: dict[str, archivers.Mode]) -> dict:
    """Which paths lost which property, by mode. A mode that keeps everything has an empty entry."""
    refused = evidence.refusals(lambda: archivers.probe(modes))
    lost = {name: {} for name in modes}
    for item in refused:
        lost[item["subject"]][item["path"].rpartition("/")[2]] = item["related"]
    return {"lost": lost, "codes": sorted({item["code"] for item in refused})}


@ticket.reference("Pack and unpack symbolic links, hard links and files of three owners with the modes of the build.",
                  expected="The unpacked copy has the same links, owners and other properties.",
                  require={"lost": {"tar": {}, "bsdtar": {}, "mksquashfs": {}}, "codes": []}, inputs=(PINS,))
def modes_of_the_build(work):
    (work / "sample").mkdir()
    archivers.make_sample(work / "sample")
    declared = archivers.inventory(work / "sample")
    return {**table(archivers.BUILD_MODES), "properties": list(archivers.PROPERTIES),
            "declared": {path: {name: values[name] for name in ("ownership", "mode", "symbolicLinks", "hardLinks")}
                         for path, values in declared.items()}}


@ticket.contrasting("Unpack with tar --no-same-owner; pack with mksquashfs -all-root.",
                    expected="Ownership is flagged as a capability that these modes do not have.",
                    require={"lost": {
                        "tar --no-same-owner": {"ownership": ["home/user", "home/user/absolute", "home/user/notes",
                                                              "usr/bin/helper"]},
                        "mksquashfs -all-root": {"ownership": ["home/user", "home/user/absolute", "home/user/notes",
                                                               "usr/bin/helper"]}},
                        "codes": ["capability-missing"]}, inputs=(PINS,))
def modes_that_lose_owners(work):
    tar, squashfs = archivers.BUILD_MODES["tar"], archivers.BUILD_MODES["mksquashfs"]
    return table({"tar --no-same-owner": dataclasses.replace(tar, unpack=(*tar.unpack, "--no-same-owner")),
                  "mksquashfs -all-root": dataclasses.replace(squashfs, pack=(*squashfs.pack, "-all-root"))})
