"""OSB-053: a notice belongs to one revision of a component."""
import evidence
from lab import FIXTURE, NEWER_LEAF, Lab
from review import LEAF, REVIEWS, component, ledger, review_of, reviewed_lock

ticket = evidence.Ticket(
    "OSB-053", "Component notice map",
    limits=("The ledger finds the notices that a review names. Whether they are the required ones is for the "
            "reviewer.",))


@ticket.reference("Join a reviewed notice with the exact package revision.",
                  expected="The notice is at its path in the staged files.",
                  require={"digestIsReviewed": True, "verdict": "eligible", "notices": [
                      {"path": "usr/share/licenses/leaf/LICENSE", "state": "present"}]}, inputs=(FIXTURE, REVIEWS))
def same_revision(work):
    with Lab(work) as lab:
        leaf = component(ledger(lab, "ledger.json", reviewed_lock(lab, "reviewed.lock.json")), LEAF)
    record = review_of(evidence.parse_json((work / "redistribution/reviews.json").read_bytes()), LEAF)
    return {"version": leaf["version"], "digest": leaf["digest"], "review": leaf["review"],
            "digestIsReviewed": record["digest"] == leaf["digest"], "verdict": leaf["verdict"],
            "notices": [{key: notice[key] for key in ("path", "state")} for notice in leaf["notices"]]}


@ticket.contrasting("Replace leaf 1 with leaf 2, which has the same notice, and keep the review of leaf 1.",
                    expected="Stale evidence. The approval is not inherited.",
                    require={"version": "2-1", "verdict": "pending", "reasons": ["stale-review"], "notices": [
                        {"path": "usr/share/licenses/leaf/LICENSE", "state": "stale"}]}, inputs=(FIXTURE, REVIEWS))
def replaced_package(work):
    with Lab(work) as lab:
        newer = (lab.root / NEWER_LEAF).read_bytes()
        lock = reviewed_lock(lab, "replaced.lock.json", leaf={
            "version": "2-1", "filename": "leaf-2-1-x86_64.pkg.tar", "size": len(newer),
            "digest": "sha256:" + evidence.sha256(newer).hexdigest()})
        result = ledger(lab, "ledger.json", lock, files={LEAF: lab.root / NEWER_LEAF})
    leaf = component(result, LEAF)
    return {"version": leaf["version"], "digest": leaf["digest"], "review": leaf["review"],
            "verdict": leaf["verdict"], "reasons": leaf["reasons"],
            "notices": [{key: notice[key] for key in ("path", "state")} for notice in leaf["notices"]]}
