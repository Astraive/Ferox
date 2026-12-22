"""What the redistribution cases share: a lock whose image packages all point to made-up reviews."""
import evidence
from lab import Lab
from ferox_image.ledger import decode_reviews, make_ledger

REVIEWS = "tests/evidence/fixtures/redistribution"
APP, LEAF, RADIO, TOOL = "image:core/app", "image:core/leaf", "image:extra/radio-firmware", "build:extra/tool"


def reviewed_lock(lab: Lab, name: str, **changes):
    """changes maps a package name to other fields, or to None to leave it unreviewed."""
    def edit(lock):
        for row in lock["packages"]:
            if row["target"] == "image" and changes.get(row["name"], {}) is not None:
                row.update(redistribution="approved", review=f"made-up-review-{row['name']}")
                row.update(changes.get(row["name"], {}))
    return lab.locked(name, edit)


def ledger(lab: Lab, output: str, lock, edit=lambda reviews: None, shipped=None, files=None) -> dict:
    """Make the ledger with the production code, and save it and the changed reviews beside the inputs.

    files gives other package files than those in the store, by package key.
    """
    reviews = evidence.changed(lab.work / "redistribution/reviews.json", f"for-{output}", edit)
    lab.fill()
    places = {package.key: lab.file(package.key) for package in lab.lock.packages} | (files or {})
    result = make_ledger(lock, lambda package: places[package.key], decode_reviews(reviews), shipped)
    (lab.work / output).write_text(evidence.spell(result), encoding="utf-8")
    return result


def component(result: dict, key: str) -> dict:
    return next(row for row in result["components"] if row["key"] == key)


def review_of(reviews: dict, key: str) -> dict:
    return next(row for row in reviews["reviews"] if row["component"] == key)
