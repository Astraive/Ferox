"""OSB-222: the index of what a start reads holds the digests of the staged files themselves."""
import evidence
from ferox_image.acquire import file_digest
from ferox_image.medium import check_index
from medium_fixture import INITRAMFS, INPUTS, KERNEL, LIMIT, with_lab

ticket = evidence.Ticket(
    "OSB-222", "Boot payload index",
    limits=(LIMIT, "After writing, a build reads the same files back from the ISO and compares their digests with the index."))
ROOT = "/ferox/x86_64/airootfs.sfs"


@ticket.reference(
    "Index the staged kernel, initramfs, root and boot files.",
    expected="Each mapped identity resolves to the intended media object.",
    require={"matches": [f"/{KERNEL}", f"/{INITRAMFS}", ROOT, f"partition/{KERNEL}", f"partition/{INITRAMFS}"],
             "stale": []}, inputs=INPUTS)
def staged_files(work):
    def look(lab):
        made = lab.index()
        real = {f"/{KERNEL}": lab.tree[f"/{KERNEL}"], f"/{INITRAMFS}": lab.tree[f"/{INITRAMFS}"], ROOT: lab.tree[ROOT],
                f"partition/{KERNEL}": lab.partition[f"/{KERNEL}"], f"partition/{INITRAMFS}": lab.partition[f"/{INITRAMFS}"]}
        return {"matches": [name for name, path in real.items() if made["files"][name] == file_digest(path)],
                "stale": evidence.refusals(lambda: check_index(made, lab.tree, lab.partition)), "index": made}
    return with_lab(work, look)


@ticket.contrasting("Replace the staged kernel after the index was made, and take the root away.",
                    expected="Detect the stale entry before authoring.",
                    require={"stale": [["stale-entry", f"/{KERNEL}"], ["stale-entry", ROOT]]}, inputs=INPUTS)
def replaced_kernel(work):
    def look(lab):
        made = lab.index()
        lab.write("tree", {KERNEL: "another kernel"})
        (lab.root / f"tree{ROOT}").unlink()
        return {
            "stale": sorted([item["code"], item["subject"]]
                            for item in evidence.refusals(lambda: check_index(made, lab.tree, lab.partition)))
        }
    return with_lab(work, look)
