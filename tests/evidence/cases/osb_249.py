"""OSB-249: a receipt does not pass to another image that takes the place of its own."""
import importlib.util
import json
import shutil
import subprocess

import evidence
from ferox_image import candidate, workspace
from ferox_image.documents import sha256

_spec = importlib.util.spec_from_file_location("img_005", evidence.HERE / "cases/img_005.py")
_small = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_small)
ticket = evidence.Ticket(
    "OSB-249", "Artifact replacement check",
    limits=("Made-up results of a few bytes, promoted with the code of scripts/build-iso.sh. The boot and installation tests of the image workflow "
            "refuse an ISO that is not the one of the build receipt they get.",))
LOCK, ISO = _small.LOCK, _small.ISO
NAMES = (ISO, "packages.lock.json", "contents.json.gz", candidate.RECEIPT)


def promoted(work, name: str, data: bytes):
    """A whole result with its checksums, under its name."""
    directory, lock = _small.result(work)
    (directory / ISO).write_bytes(data)
    receipt = json.loads((directory / candidate.RECEIPT).read_bytes())
    described = _small.contents.read(directory / "contents.json.gz")
    described["image"] |= {"digest": sha256(data), "bytes": len(data)}
    _small.contents.write(described, directory / "contents.json.gz")
    receipt["image"] |= {"sha256": sha256(data)[7:], "sizeBytes": len(data)}
    receipt["contents"]["sha256"] = sha256((directory / "contents.json.gz").read_bytes())[7:]
    (directory / candidate.RECEIPT).write_text(json.dumps(receipt))
    (directory / "SHA256SUMS").write_text("".join(f"{sha256((directory / file).read_bytes())[7:]}  {file}\n" for file in NAMES))
    workspace.promote(directory, work / name, NAMES)
    return work / name, lock


def digest(path) -> str:
    return subprocess.run(["sha256sum", path], check=True, capture_output=True, text=True).stdout.split()[0]


@ticket.reference("Promote a checked image together with its receipt, and look its digest up in the receipt, in SHA256SUMS and with sha256sum.",
                  expected="Independent lookup resolves the same digest.", require={"digests": 1, "problems": []}, inputs=(LOCK,))
def matching_receipt(work):
    output, lock = promoted(work, "output", b"the bytes of an image\n")
    receipt = json.loads((output / candidate.RECEIPT).read_bytes())
    listed = dict(reversed(line.split()) for line in (output / "SHA256SUMS").read_text().splitlines())
    found = {receipt["image"]["sha256"], listed[ISO], digest(output / ISO)}
    problems = evidence.refusals(lambda: candidate.verify(output, lock))
    shutil.rmtree(output)
    return {"digests": len(found), "problems": problems, "digest": sorted(found)}


@ticket.contrasting("Put a second whole image of the same size under the old file name. Then replace its contents and its checksums, too, and keep "
                    "only the old receipt.",
                    expected="Detect the stale pairing before using the result.",
                    require={"secondIsWhole": [], "image": [["changed-file", ISO]], "allButTheReceipt": [["changed-file", "contents.json.gz"]],
                             "checksums": [["changed-result", ISO]], "earlierEvidence": ["other-image"]}, inputs=(LOCK,))
def second_candidate(work):
    first, lock = promoted(work, "first", b"the bytes of an image\n")
    second, _ = promoted(work, "second", b"the bytes of another.\n")

    def codes(action):
        return [[item["code"], item["subject"]] for item in evidence.refusals(action)]
    whole = codes(lambda: candidate.verify(second, lock))
    # A test receipt about the first image, offered for the second one.
    old = candidate.Candidate(json.loads((second / candidate.RECEIPT).read_bytes())["image"]["sha256"], "0" * 40, {"a test": "1"})
    _, wrong = candidate.eligible(old, [("start", {
        "subject": {"kind": "image", "sha256": digest(first / ISO)}, "source": {"revision": "0" * 40},
        "target": {"id": "small", "modality": "vm", "configuration": "small"}, "procedure": {"id": "a test", "revision": "1"},
        "observation": {"limitations": ["small"]}})])
    shutil.copyfile(second / ISO, first / ISO)
    image = codes(lambda: candidate.verify(first, lock))
    checksums = codes(lambda: workspace.check_result(first, NAMES))
    for name in ("contents.json.gz", "SHA256SUMS"):
        shutil.copyfile(second / name, first / name)
    rest = codes(lambda: candidate.verify(first, lock))
    for directory in (first, second):
        shutil.rmtree(directory)
    return {"secondIsWhole": whole, "image": image, "allButTheReceipt": rest, "checksums": checksums,
            "earlierEvidence": [item.code for item in wrong]}
