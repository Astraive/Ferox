"""OSB-054: firmware inside a package needs its own decision."""
import evidence
from lab import FIXTURE, Lab
from review import RADIO, REVIEWS, component, ledger, review_of, reviewed_lock
from ferox_image.ledger import EMBEDDED

ticket = evidence.Ticket(
    "OSB-054", "Embedded-resource ledger",
    limits=("The approvals here are made up. The licensing reviewer has not decided about any real firmware file: in "
            "the ledger of the real lock every one of them is unreviewed.",
            f"Resources are the files below {' and '.join(EMBEDDED)}, and any other file that a review lists. "
            "Firmware linked into another file is not detected.",))


def resources(result: dict) -> dict:
    row = component(result, RADIO)
    return {"verdict": row["verdict"], "reasons": row["reasons"],
            "resources": {item["path"].rpartition("/")[2]: item["decision"] for item in row["embedded"]},
            "sources": {item["path"].rpartition("/")[2]: item["source"] for item in row["embedded"]},
            "openItems": result["image"]["openItems"]}


@ticket.reference("List a package whose two firmware files are each approved with their own source.",
                  expected="Each file is accounted for by itself.",
                  require={"verdict": "eligible", "resources": {"a.bin": "approved", "b.bin": "approved"},
                           "openItems": 0}, inputs=(FIXTURE, REVIEWS))
def approved_resources(work):
    with Lab(work) as lab:
        return resources(ledger(lab, "ledger.json", reviewed_lock(lab, "reviewed.lock.json")))


@ticket.contrasting("Keep the approval of the package, with one file still under review; then with that file not "
                    "listed at all.",
                    expected="The open file prevents an affirmative verdict for the package and the image.",
                    require={"verdicts": ["pending", "pending"], "reasons": [["unreviewed-resource"]] * 2,
                             "openItems": [1, 1], "secondFile": ["unreviewed", "unreviewed"]},
                    inputs=(FIXTURE, REVIEWS))
def open_resource(work):
    with Lab(work) as lab:
        lock = reviewed_lock(lab, "reviewed.lock.json")
        edits = {"under-review.json": lambda resources: resources[1].update(decision="unreviewed"),
                 "not-listed.json": lambda resources: resources.pop()}
        results = [resources(ledger(lab, name, lock, lambda reviews: edit(review_of(reviews, RADIO)["embedded"])))
                   for name, edit in edits.items()]
    return {"verdicts": [item["verdict"] for item in results], "reasons": [item["reasons"] for item in results],
            "openItems": [item["openItems"] for item in results],
            "secondFile": [item["resources"]["b.bin"] for item in results]}
