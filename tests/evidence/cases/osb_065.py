"""OSB-065: a result gets its name in one step, with its receipt."""
import json

import evidence
from small_build import FIXTURE, RESULT, Lab
from ferox_image import workspace
from ferox_image.documents import sha256

ticket = evidence.Ticket(
    "OSB-065", "Promotion timeline",
    limits=("A kill of the process, not a loss of power: the files are flushed to the disk before the name appears, but no "
            "disk was cut off here.",))


@ticket.reference("Finish a build, and look at the output directory before and after the promotion.",
                  expected="Expose its receipt and bytes together.",
                  require={"timeline": [["image.bin written", []], ["receipt written", []], ["promoted", sorted((*RESULT, "SHA256SUMS"))]],
                           "receiptMatches": True}, inputs=(FIXTURE,))
def whole_candidate(work):
    with Lab(work) as lab:
        timeline = []
        for label, options in (("image.bin written", ("--stop", "payload-only")),
                               ("receipt written", ("--stop", "before-promotion")), ("promoted", ())):
            lab.run("image", *options)
            timeline.append([label, lab.files("image")])
        image = sha256((lab.root / "image/image.bin").read_bytes())
        return {"timeline": timeline, "receiptMatches": lab.receipt("image")["image"] == image}


@ticket.contrasting("Kill a second build for the same output after it wrote only the payload; then try to promote that part, "
                    "and a whole one.",
                    expected="The previous complete result stays intact.",
                    require={"second": "killed", "unchanged": True, "partial": ["incomplete-result", "incomplete-result"],
                             "whole": ["existing-output"], "newBuild": ["existing-output (output)"]}, inputs=(FIXTURE,))
def payload_only(work):
    with Lab(work) as lab:
        lab.run("spare")  # a whole result, to stand for a build that began before "image" was there
        second = lab.run("image", "--stop", "payload-only")
        part = next(lab.root.glob(".image.part-*"))
        lab.run("image")
        before = evidence.digests(lab.root / "image")
        partial = evidence.refusals(lambda: workspace.promote(part, lab.root / "image", RESULT))
        whole = evidence.refusals(lambda: workspace.promote(lab.root / "spare", lab.root / "image", RESULT))
        again = lab.run("image")
        return {"second": second["ended"], "unchanged": evidence.digests(lab.root / "image") == before,
                "partial": [item["code"] for item in partial], "missing": [item["subject"] for item in partial],
                "whole": [item["code"] for item in whole], "newBuild": again["trace"],
                "receipt": sorted(json.loads((lab.root / "image/receipt.json").read_bytes()))}
