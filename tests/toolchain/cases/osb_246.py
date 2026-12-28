"""OSB-246: the parts of a finished image have identities below the digest of the image, and all of them agree."""
import copy
import subprocess

import evidence
from ferox_image import candidate, contents
from ferox_image.documents import sha256
from two_jobs import INITRAMFS, INPUTS, KERNEL, LIMIT, Job

ticket = evidence.Ticket(
    "OSB-246", "Nested artifact identity map",
    limits=(LIMIT, "bsdtar is the second reader. The image workflow runs scripts/image-contents.py review on each real image."))
ROOT = "/small/x86_64/airootfs.sfs"
NAMES = (ROOT, KERNEL, INITRAMFS)


def candidate_of(work, place, **options):
    """A job, its medium beside the case, and the receipt with what the build read back from it."""
    job, iso = Job(work, place), work / f"{place}.iso"
    job.build(keep=lambda finished: iso.write_bytes(finished.read_bytes()), **options)
    job.receipt["medium"] = {"payload": {**job.contents["loader"], ROOT: job.contents["root"]["packing"]["digest"]}}
    return job, iso


@ticket.reference("Read the root, the kernel, the initial archive and the loaders from the finished medium, and compare them with the two "
                  "records of the build.",
                  expected="Internal file identities and the external digest agree with independent reads.",
                  require={"imageAgrees": True, "bsdtar": {name: True for name in NAMES}, "problems": []}, inputs=INPUTS)
def inspected_image(work):
    job, iso = candidate_of(work, "first")
    found = {}
    problems = evidence.refusals(lambda: found.update(candidate.components(iso, job.receipt, job.contents)))
    second = {name: sha256(subprocess.run(["bsdtar", "-xOf", iso, name[1:]], check=True, capture_output=True).stdout) for name in NAMES}
    digest = subprocess.run(["sha256sum", iso], check=True, capture_output=True, text=True).stdout.split()[0]
    iso.unlink()
    return {"imageAgrees": found["image"] == f"sha256:{digest}" == f"sha256:{job.receipt['image']['sha256']}",
            "bsdtar": {name: second[name] == found["parts"][name] for name in NAMES}, "problems": problems, "map": found}


@ticket.contrasting("Offer the contents of an earlier image, whose root had another file. Then give them the digest of the new image, too.",
                    expected="Reject the stale component receipt.",
                    require={"stale": [["stale-component", ROOT, ["contents"]], ["other-image", "/contents", ["contents"]]],
                             "relabelled": [["stale-component", ROOT, ["contents"]]]}, inputs=INPUTS)
def earlier_inventory(work):
    earlier, old = candidate_of(work, "earlier", change_root=lambda root: (root / "etc/hostname").write_text("earlier\n"))
    job, iso = candidate_of(work, "present")
    relabelled = copy.deepcopy(earlier.contents) | {"image": job.contents["image"]}

    def problems(described):
        return [[item["code"], item["path"], item["related"]]
                for item in evidence.refusals(lambda: candidate.components(iso, job.receipt, described))]
    result = {"stale": problems(earlier.contents), "relabelled": problems(relabelled),
              "sameDigest": contents.file_digest(old) == contents.file_digest(iso)}
    old.unlink()
    iso.unlink()
    return result
