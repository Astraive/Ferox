"""IMG-005: a result can be checked against its receipt, and the receipt against the reviewed inputs."""
import json

import evidence
from ferox_image import candidate, contents
from ferox_image.documents import sha256
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "IMG-005", "Candidate receipt check",
    limits=("A made-up result of a few bytes, with a receipt of the real form. The image workflow runs the same check, "
            "scripts/image-contents.py verify, on each built image.",))
LOCK = "tests/evidence/fixtures/input-lock.json"
ISO = "ferox-small.iso"


def result(work):
    """What scripts/build-iso.sh puts into a result, in small."""
    directory, lock = work / "result", decode((work / "input-lock.json").read_bytes())
    directory.mkdir()
    (directory / ISO).write_bytes(b"the bytes of an image\n")
    (directory / "packages.lock.json").write_text("{}\n")
    digest = {name: sha256((directory / name).read_bytes()).partition(":")[2] for name in (ISO, "packages.lock.json")}
    contents.write({"kind": "ferox-image-contents", "schemaVersion": 1, "root": {"paths": {".": {"type": "directory"}}},
                    "image": {"digest": f"sha256:{digest[ISO]}", "bytes": 22}}, directory / "contents.json.gz")
    receipt = {"schemaVersion": 2, "kind": "ferox-image-build", "status": "prototype; not signed, published or supported",
               "image": {"filename": ISO, "sha256": digest[ISO], "sizeBytes": 22},
               "source": {"revision": "0" * 40}, "architecture": "x86_64", "firmware": ["bios", "uefi"],
               "inputs": {"lock": {"identity": lock.identity}},
               "packageLock": {"filename": "packages.lock.json", "sha256": digest["packages.lock.json"]},
               "contents": {"filename": "contents.json.gz",
                            "sha256": sha256((directory / "contents.json.gz").read_bytes()).partition(":")[2]}}
    (directory / candidate.RECEIPT).write_text(json.dumps(receipt, indent=2))
    return directory, lock


def clear(directory) -> None:
    """Compressed bytes depend on the computer's zlib, so neither they nor their digest belong in the record."""
    for name in ("contents.json.gz", candidate.RECEIPT):
        (directory / name).unlink()


@ticket.reference("Check a result against its receipt and the lock it was made from.",
                  expected="The file is verified, and the locked input record is identified.",
                  require={"problems": [], "lockNamed": True, "architecture": "x86_64", "firmware": ["bios", "uefi"], "claims": []},
                  inputs=(LOCK,))
def whole_result(work):
    directory, lock = result(work)
    found = {}
    problems = evidence.refusals(lambda: found.update(candidate.verify(directory, lock)))
    clear(directory)
    return {"problems": problems, "lockNamed": found["inputs"]["lock"]["identity"] == lock.identity, "status": found["status"],
            "architecture": found["architecture"], "firmware": found["firmware"],
            "claims": [name for name in candidate.CLAIMS if name in found]}


@ticket.contrasting("Change one byte of the image; cut it short; use another lock; and let the receipt claim a release.",
                    expected="Modified or incomplete files fail verification, and a receipt cannot claim more than a build.",
                    require={"changed": [["changed-file", ISO]], "cut": [["incomplete-file", ISO]],
                             "otherLock": [["other-lock", "inputs.lock.json"]], "claim": [["false-claim", "released"]]}, inputs=(LOCK,))
def altered_results(work):
    directory, lock = result(work)
    image, receipt = directory / ISO, directory / candidate.RECEIPT
    data, text = image.read_bytes(), receipt.read_text()

    def codes(other=lock):
        return [[item["code"], item["subject"]] for item in evidence.refusals(lambda: candidate.verify(directory, other))]
    seen = {}
    image.write_bytes(data.replace(b"bytes", b"bytez"))
    seen["changed"] = codes()
    image.write_bytes(data[:-1])
    seen["cut"] = codes()
    image.write_bytes(data)
    other = evidence.changed(work / "input-lock.json", "other-lock.json", lambda value: value["packages"][0].update(size=1))
    seen["otherLock"] = codes(decode(other))
    receipt.write_text(json.dumps(json.loads(text) | {"released": True}))
    seen["claim"] = codes()
    clear(directory)
    return seen
