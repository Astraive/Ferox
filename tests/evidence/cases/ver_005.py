"""VER-005: whether two build receipts may stand for two independent clean builds."""
import evidence
from ferox_image.contents import compare, pairing

FIXTURE = "tests/evidence/fixtures/build-pair.json"
NEEDED = ("build/id", "build/resumed", "inputs/lock/identity", "build/components", "tools/buildRoot", "sourceDateEpoch", "image/sha256")
ticket = evidence.Ticket(
    "VER-005", "Paired receipt check", limits=
    ("Made-up receipts with the fields that the check reads. The image workflow applies it to the receipts of two builds on two computers.",
     "An eligible pair says nothing about the images: scripts/image-contents.py compare compares their bytes afterwards.",
     "The run number is random and the receipts are not signed, so somebody who writes a receipt by hand can deceive the check."))


def pair(work, edit=lambda first, second: None) -> dict:
    def both(value):
        edit(value["first"], value["second"])
    value = evidence.parse_json(evidence.changed(work / "build-pair.json", "used-pair.json", both))
    result = pairing(value["first"], value["second"])
    return {**result, "codes": [row["code"] for row in result["reasons"]]}


def left_out(place: str):
    """Take one field out of the second receipt."""
    def edit(first, second):
        *parts, last = place.split("/")
        for part in parts:
            second = second[part]
        del second[last]
    return edit


@ticket.reference(
    "Pair two builds of the same inputs from two computers. One had its inputs from an earlier download, and their tar differs.",
    expected="Eligible, with the differences of the surroundings listed and not judged.", require={
        "status": "eligible", "codes": [], "coldOrigin": [True, True],
        "variance": {"inputsFromEarlierDownload": [0, 341], "hostTools": [{"path": "tar", "values": ["tar 1.35", "tar 1.34"]}]}
    }, inputs=(FIXTURE,))
def two_computers(work):
    return pair(work)


@ticket.reference("Let the two images have other digests.", expected="The pair stays eligible: its bytes are the next question.",
                  require={"status": "eligible"}, inputs=(FIXTURE,))
def other_bytes(work):
    return pair(work, lambda first, second: second["image"].update(sha256="f" * 64))


@ticket.contrasting("Offer one receipt twice, with the time and the file name changed in the copy.",
                    expected="Duplicate, although the digests agree.", require={"status": "duplicate",
                                                                                "codes": ["same-build"]}, inputs=(FIXTURE,))
def copied_receipt(work):
    def copy(first, second):
        second.clear()
        second.update(first | {"finishedAt": "2026-12-24T00:00:00Z", "image": first["image"] | {"filename": "second.iso"}})
    return pair(work, copy)


@ticket.contrasting(
    "Change the lock of the second build, and in another pair let it go on after a stop.",
    expected="Incomparable, with the part that differs.", require={
        "otherLock": ["incomparable", ["other-inputs"], ["/lock"]],
        "resumed": ["incomparable", ["resumed-build"], ["/1/build/resumed"]]
    }, inputs=(FIXTURE,))
def other_inputs(work):
    def shown(edit):
        result = pair(work, edit)
        return [result["status"], result["codes"], [row["at"] for row in result["reasons"]]]
    return {"otherLock": shown(lambda first, second: second["inputs"]["lock"].update(identity="sha256:" + "2" * 64)),
            "resumed": shown(lambda first, second: second["build"].update(resumed=True))}


@ticket.contrasting(
    "Take one field after another out of the second receipt: the identity of the run, whether it went on after a stop, the lock, the "
    "components of the job, the tools, the time of the source and the digest of the image. In one more, set the identity to nothing.",
    expected="Blocked, with the field that is missing. Neither eligible nor a failure of the check.", require={
        "blocked": {place: ["blocked", ["missing-evidence"], [f"/1/{place}"]] for place in NEEDED},
        "nothing": ["blocked", ["missing-evidence"], ["/1/build/id"]], "comparison": ["missing-evidence"]
    }, inputs=(FIXTURE,))
def missing_evidence(work):
    def shown(edit):
        result = pair(work, edit)
        return [result["status"], result["codes"], [row["at"] for row in result["reasons"]]]
    seen = {place: shown(left_out(place)) for place in NEEDED}
    nothing = shown(lambda first, second: second["build"].update(id=None))
    receipts = evidence.parse_json((work / "build-pair.json").read_bytes())
    del receipts["second"]["image"]["sha256"]
    refused = evidence.refusals(lambda: compare({}, {}, (receipts["first"], receipts["second"])))
    return {"blocked": seen, "nothing": nothing, "comparison": [item["code"] for item in refused]}
