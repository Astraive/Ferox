"""OSB-028: what a changed lock means for a reviewed candidate."""
from dataclasses import asdict

import evidence
from ferox_image.lock import decode, reconcile

ticket = evidence.Ticket(
    "OSB-028", "Reviewed lock change example",
    limits=("The receipt is a made-up label for a check that was done with the reviewed plan.",
            "The explanation for people is docs/architecture/image-input-lock.md."))
LOCK = "tests/evidence/fixtures/input-lock.json"


def change(work, name: str, edit) -> dict:
    reviewed = decode((work / "input-lock.json").read_bytes())
    proposed = decode(evidence.changed(work / "input-lock.json", name, edit))
    result = reconcile(reviewed, proposed)
    # A receipt names the plan it was made for.
    receipts = {reviewed.identity: "receipt-of-the-reviewed-plan"}
    return asdict(result) | {"state": result.state, "receiptThatStillApplies": receipts.get(proposed.identity)}


@ticket.reference("Compare a comment-only edit with an actual recipe change.",
                  expected="Explain which identity and receipt are preserved for each.",
                  require={"comment.state": "reviewed", "comment.receipt": "receipt-of-the-reviewed-plan",
                           "recipe.state": "pending-reconciliation", "recipe.receipt": None}, inputs=(LOCK,))
def comment_or_recipe(work):
    comment = change(work, "comment.json", lambda lock: lock.update(note="Another comment."))
    recipe = change(work, "recipe.json", lambda lock: lock["recipe"].update(revision="git-sha1:" + "2" * 40))
    return {"comment": comment, "comment.state": comment["state"],
            "comment.receipt": comment["receiptThatStillApplies"],
            "recipe": recipe, "recipe.state": recipe["state"], "recipe.receipt": recipe["receiptThatStillApplies"]}


@ticket.contrasting("Edit an input byte count without reviewing the new lock.",
                    expected="Keep the affected candidate pending reconciliation.",
                    require={"state": "pending-reconciliation", "receiptThatStillApplies": None,
                             "changes": ["/packages/image:core/app/size: 300 -> 301"]}, inputs=(LOCK,))
def unreviewed_byte_count(work):
    return change(work, "byte-count.json", lambda lock: lock["packages"][3].update(size=301))
