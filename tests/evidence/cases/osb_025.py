"""OSB-025: an alias is only a label beside an immutable snapshot identity."""
import evidence
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-025", "Snapshot validation cases",
    limits=("The addresses are reserved .invalid names. The decoder has no code that could open them.",
            "The identity fixes bytes. It does not say that the bytes were still available or whom to trust."))
LOCK = "tests/evidence/fixtures/input-lock.json"


@ticket.reference("Read an alias that carries its immutable identity, then move the same snapshot to another address.",
                  expected="The locator stays separate from the identity.",
                  require={"alias": "2026-01-02", "locatorChanged": True, "identityChanged": False}, inputs=(LOCK,))
def alias_with_identity(work):
    def move(lock):
        for index in lock["snapshot"]["indexes"]:
            index["locator"] = index["locator"].replace("archive.example", "mirror.example")

    first = decode((work / "input-lock.json").read_bytes()).snapshot
    second = decode(evidence.changed(work / "input-lock.json", "moved.json", move)).snapshot
    return {"alias": first.alias, "identity": first.identity,
            "locators": [index.locator for index in second.indexes],
            "locatorChanged": [index.locator for index in first.indexes] != [index.locator for index in second.indexes],
            "identityChanged": first.identity != second.identity}


@ticket.contrasting("Supply an alias with no fixed revision: once without indexes, once with an index without digest.",
                    expected="Report the missing identity before any lookup.",
                    require={
                        "aliasOnly": [{"code": "missing-identity", "path": "/snapshot/indexes", "subject": None,
                                       "related": []}],
                        "noDigest": [{"code": "missing-identity", "path": "/snapshot/indexes/0/digest",
                                      "subject": "index:core", "related": []}],
                    }, inputs=(LOCK,))
def alias_without_identity(work):
    edits = {"aliasOnly": lambda lock: lock["snapshot"].pop("indexes"),
             "noDigest": lambda lock: lock["snapshot"]["indexes"][0].pop("digest")}
    return {name: evidence.refusals(lambda: decode(evidence.changed(work / "input-lock.json", f"{name}.json", edit)))
            for name, edit in edits.items()}
