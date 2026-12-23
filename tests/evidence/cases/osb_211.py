"""OSB-211: which formats could hold the packed root, and why one was chosen."""
import evidence
from ferox_image import kernel, packing

POLICY, CONFIGURATION = "image/packed-root.json", "image/kernel/config.x86_64"
ticket = evidence.Ticket(
    "OSB-211", "Payload format decision table",
    limits=("The readers are those of the reviewed kernel configuration. What each format keeps is from its documentation; a build shows it for "
            "the selected one, by unpacking.", "The sizes of the other formats were not measured, so the table names none.",
            "The review of the decision itself is the reviewer's."))


def options(work) -> dict[str, str]:
    return kernel.read_options((work / "config.x86_64").read_bytes())


@ticket.reference("Compare five formats with the readers of the start's kernel and with what the root has to keep.",
                  expected="Record a reviewed selection or unresolved requirement.",
                  require={"selected": "squashfs-zstd", "eligible": ["squashfs-zstd", "squashfs-xz", "erofs-zstd"],
                           "excluded": {"squashfs-lzma": ["Linux has none"], "tar-zstd": ["Linux has none"]}}, inputs=(POLICY, CONFIGURATION))
def decision(work):
    result = packing.decide(packing.decode((work / "packed-root.json").read_bytes()), options(work))
    return result | {"eligible": [name for name, row in result["table"].items() if row["eligible"]],
                     "excluded": {name: row["missingReader"] for name, row in result["table"].items() if not row["eligible"]}}


@ticket.contrasting("Offer a format of half the size that only a module outside of Linux can read, and select it.",
                    expected="Exclude it despite its size advantage.",
                    require={"eligible": False, "smallest": "dwarfs-zstd", "refused": [
                        {"code": "ineligible-format", "path": "/selected", "subject": "dwarfs-zstd", "related": ["CONFIG_DWARFS_FS"]}]},
                    inputs=(POLICY, CONFIGURATION))
def smaller_without_a_reader(work):
    def add(value):
        value["candidates"]["squashfs-zstd"]["size"] = 1000
        value["candidates"]["dwarfs-zstd"] = {"fileSystem": "dwarfs", "compression": "zstd", "reader": ["CONFIG_DWARFS_FS"],
                                              "keeps": value["required"], "note": "Made up for this case.", "size": 500}
    offered = packing.decode(evidence.changed(work / "packed-root.json", "offered.json", add))
    table = packing.decide(offered, options(work))["table"]
    chosen = offered | {"selected": "dwarfs-zstd"}
    sizes = {name: row["size"] for name, row in table.items() if row["size"]}
    return {"eligible": table["dwarfs-zstd"]["eligible"], "sizes": sizes, "smallest": min(sizes, key=sizes.get),
            "refused": evidence.refusals(lambda: packing.decide(chosen, options(work)))}
