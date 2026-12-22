"""OSB-049: one failed object blocks everything that needs it, and hides nothing else."""
import evidence
from lab import FIXTURE, Lab, reasons, states

ticket = evidence.Ticket(
    "OSB-049", "Admission impact graph",
    limits=("The graph follows the requirements in the lock, which are the ones pacman resolved.",))
LEAF, APP, VIEW = "image:core/leaf", "image:core/app", "image:core/view-basic"


@ticket.reference("Admit a shared package that two others need.",
                  expected="Both rest on the same accepted proof.",
                  require={"app": "admitted", "view-basic": "admitted", "sameProof": True}, inputs=(FIXTURE,))
def shared_prerequisite(work):
    with Lab(work) as lab:
        lab.fill()
        report = lab.admit("shared.json")
    rows = {row["key"]: row for row in report["inputs"]}
    return {"app": rows[APP]["state"], "view-basic": rows[VIEW]["state"], "leafProof": rows[LEAF]["proof"],
            "sameProof": rows[APP]["prerequisites"][LEAF] == rows[VIEW]["prerequisites"][LEAF] == rows[LEAF]["proof"],
            "prerequisites": {key: list(rows[key]["prerequisites"]) for key in (APP, VIEW)}}


@ticket.contrasting("Damage the shared package, and the unrelated firmware package too.",
                    expected="Both consumers are blocked, and the unrelated finding is still there.",
                    require={
                        "blockedBy": {APP: [LEAF], VIEW: [LEAF], "build:extra/tool": ["build:core/leaf"]},
                        "failed": ["build:core/leaf", LEAF, "image:extra/radio-firmware"],
                        "findings": [
                            {"code": "content-mismatch", "path": "/packages/1", "subject": "build:core/leaf",
                             "related": []},
                            {"code": "content-mismatch", "path": "/packages/1", "subject": LEAF, "related": []},
                            {"code": "content-mismatch", "path": "/packages/6",
                             "subject": "image:extra/radio-firmware", "related": []}]}, inputs=(FIXTURE,))
def failed_prerequisite(work):
    with Lab(work) as lab:
        lab.fill()
        for key in (LEAF, "image:extra/radio-firmware"):
            lab.file(key).write_bytes(b"damaged")
        report = lab.admit("impact.json")
    return {"blockedBy": {row["key"]: row["blockedBy"] for row in report["inputs"] if row["state"] == "blocked"},
            "failed": [key for key, state in states(report).items() if state == "failed"],
            "findings": reasons(report, "findings")}
