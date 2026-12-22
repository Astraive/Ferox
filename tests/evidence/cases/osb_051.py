"""OSB-051: a component can be followed from its upstream archive to the file that is shipped."""
import evidence
from lab import FIXTURE, Lab
from review import APP, REVIEWS, component, ledger, review_of, reviewed_lock
from ferox_image.archives import inventory

ticket = evidence.Ticket(
    "OSB-051", "Provenance chain example",
    limits=("The upstream archive, the package and the review are made up. Whether the recipe turns this source into "
            "this binary is the reviewer's statement; the package was not rebuilt.",
            "Real packages carry the digest of their recipe, which the ledger lists. Their sources are not reviewed.",))


def chain(row: dict) -> dict:
    return {"upstream": row["source"], "recipe": row["recipe"], "binary": row["digest"], "notices": row["notices"],
            "review": row["review"], "verdict": row["verdict"], "reasons": row["reasons"]}


@ticket.reference("Trace an upstream archive to the repacked binary and its notice.",
                  expected="Both identities point to the review record.",
                  require={"sourceIsReviewed": True, "binaryIsReviewed": True, "noticeIsUpstreams": True,
                           "review": "made-up-review-app", "verdict": "eligible"}, inputs=(FIXTURE, REVIEWS))
def full_chain(work):
    with Lab(work) as lab:
        app = component(ledger(lab, "ledger.json", reviewed_lock(lab, "reviewed.lock.json")), APP)
    record = review_of(evidence.parse_json((work / "redistribution/reviews.json").read_bytes()), APP)
    archive = work / "redistribution/app-2.0.tar"
    upstream = inventory(archive)["app-2.0/LICENSE"]
    return chain(app) | {
        "sourceIsReviewed": record["source"]["digest"] == app["source"]["digest"]
        == "sha256:" + evidence.sha256(archive.read_bytes()).hexdigest(),
        "binaryIsReviewed": record["digest"] == app["digest"] and record["id"] == app["review"],
        "noticeIsUpstreams": app["notices"][0]["digest"] == upstream}


@ticket.contrasting("Remove the source locator from the review.",
                    expected="The component is flagged for review before inclusion.",
                    require={"verdict": "pending", "reasons": ["missing-source"], "openItems": 1},
                    inputs=(FIXTURE, REVIEWS))
def no_source(work):
    with Lab(work) as lab:
        result = ledger(lab, "ledger.json", reviewed_lock(lab, "reviewed.lock.json"),
                        lambda reviews: review_of(reviews, APP)["source"].pop("locator"))
    return chain(component(result, APP)) | {"openItems": result["image"]["openItems"]}
