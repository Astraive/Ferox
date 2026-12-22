"""BLD-004: what a build uses and what an image passes on are recorded apart, without approving anything."""
import evidence
from lab import FIXTURE, Lab
from review import APP, RADIO, REVIEWS, TOOL, component, ledger, reviewed_lock

ticket = evidence.Ticket(
    "BLD-004", "Early redistribution state",
    limits=("The decisions are made up. In the real lock every package is unreviewed, so its ledger has no eligible "
            "component; the distribution and licensing reviewer has not decided anything.",
            "A ledger is evidence for a review, not a release authorization."))


@ticket.reference("List one accepted package, one tool that is not shipped and one firmware package without a review.",
                  expected="The three stay distinct in the ledger and in the list of ingredients.",
                  require={"verdicts": {APP: "eligible", TOOL: "not-distributed", RADIO: "pending"},
                           "uses": {APP: "image", TOOL: "build-only", RADIO: "image"},
                           "ingredients": {APP: "eligible", RADIO: "pending"}, "openItems": 1},
                  inputs=(FIXTURE, REVIEWS))
def three_dispositions(work):
    with Lab(work) as lab:
        result = ledger(lab, "ledger.json", reviewed_lock(lab, "reviewed.lock.json", **{"radio-firmware": None}))
    rows = {key: component(result, key) for key in (APP, TOOL, RADIO)}
    listed = {row["key"]: row["verdict"] for row in result["image"]["ingredients"]}
    return {"verdicts": {key: row["verdict"] for key, row in rows.items()},
            "uses": {key: row["use"] for key, row in rows.items()},
            "ingredients": {key: listed[key] for key in rows if key in listed},
            "openItems": result["image"]["openItems"],
            "licenses": {key: row["licenses"] for key, row in rows.items()},
            "recipes": {key: row["recipe"] for key, row in rows.items()}, "note": result["note"]}


@ticket.contrasting("Claim an approval for the firmware without any review; point the lock at a review that does not "
                    "exist; leave the real decision out for everything.",
                    expected="The lock refuses the first claim, and nothing pending is listed as eligible.",
                    require={"claimWithoutReview": [{"code": "unsupported-disposition",
                                                     "path": "/packages/6/redistribution", "subject": RADIO,
                                                     "related": []}],
                             "unknownReview": ["pending", ["missing-review"]], "allUnreviewed": {"pending": 4}},
                    inputs=(FIXTURE, REVIEWS))
def unsupported_claims(work):
    with Lab(work) as lab:
        claim = evidence.refusals(lambda: lab.locked(
            "claim.lock.json", lambda lock: lock["packages"][6].update(redistribution="approved")))
        unknown = component(ledger(lab, "unknown.json", reviewed_lock(
            lab, "unknown.lock.json", **{"radio-firmware": {"review": "does-not-exist"}})), RADIO)
        return {"claimWithoutReview": claim, "unknownReview": [unknown["verdict"], unknown["reasons"]],
                "allUnreviewed": ledger(lab, "unreviewed.json", lab.lock)["image"]["verdicts"]}
