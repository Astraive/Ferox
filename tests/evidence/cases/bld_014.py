"""BLD-014: a test receipt counts only for the exact image, commit, target and procedure that it names."""
import copy
import json

import evidence
from ferox_image.candidate import Candidate, eligible

ticket = evidence.Ticket(
    "BLD-014", "Receipt eligibility check",
    limits=("A committed receipt of a real virtual machine test, and changed copies of it. Eligible means that a reviewer "
            "may look at it; it is no acceptance. scripts/draft-release.sh uses the same check for a release.",))
RECEIPTS = "tests/boot/observed/live-root-receipts.json"


def current(receipt) -> Candidate:
    return Candidate(receipt["subject"]["sha256"], receipt["source"]["revision"],
                     {receipt["procedure"]["id"]: receipt["procedure"]["revision"]})


@ticket.reference("Offer a receipt whose image, commit, target and procedure are the candidate's.",
                  expected="Only the exact, complete receipt is eligible as input to evidence review.",
                  require={"eligible": ["exact"], "problems": []}, inputs=(RECEIPTS,))
def exact_receipt(work):
    receipt = json.loads((work / "live-root-receipts.json").read_bytes())[0]
    good, found = eligible(current(receipt), [("exact", receipt)])
    return {"eligible": good, "problems": [str(item) for item in found], "class": receipt["target"]["modality"]}


@ticket.contrasting("Offer copies with the same file name but an older digest, without a target, with an older procedure, about a "
                    "fixture, and without limits.",
                    expected="Each is rejected for its own reason, also when the description is unchanged.",
                    require={"eligible": [], "problems": {
                        "older-image": ["other-image"], "no-target": ["incomplete-target"] * 3, "older-procedure": ["other-procedure"],
                        "fixture": ["not-an-image"], "no-limits": ["missing-scope"]}}, inputs=(RECEIPTS,))
def other_receipts(work):
    receipt = json.loads((work / "live-root-receipts.json").read_bytes())[0]
    copies = {name: copy.deepcopy(receipt) for name in ("older-image", "no-target", "older-procedure", "fixture", "no-limits")}
    copies["older-image"]["subject"]["sha256"] = "0" * 64
    copies["no-target"]["target"] = None
    copies["older-procedure"]["procedure"]["revision"] = "0" * 64
    copies["fixture"]["subject"]["kind"] = "fixture"
    copies["no-limits"]["observation"]["limitations"] = []
    good, found = eligible(current(receipt), copies.items())
    return {"eligible": good, "sameName": {one["subject"]["identity"] for one in copies.values()} == {receipt["subject"]["identity"]},
            "problems": {name: [item.code for item in found if item.subject == name] for name in copies}}
