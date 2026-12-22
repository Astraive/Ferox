"""OSB-039: a transfer continues only against the revision it began with."""
import evidence
from lab import APP, FIXTURE, Lab, observation
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-039", "Resume comparison receipt",
    limits=("The source identity is the address with its strong ETag. A source without one always starts again.",
            "The finished object must have the locked digest in every case."))


def app(report: dict) -> list[dict]:
    return [{key: attempt[key] for key in ("source", "outcome", "expected", "received", "resumed", "discarded")}
            for attempt in observation(report, "image:core/app")["attempts"]]


def bytes_of(lab, store: str) -> bytes:
    digest = next(package.digest for package in lab.lock.packages if package.key == "image:core/app")
    return (lab.store(store).objects / digest.partition(":")[2]).read_bytes()


@ticket.reference("Resume a partial object from a source with the same identity, beside a fresh transfer.",
                  expected="The joined bytes equal the fresh ones.",
                  require={"equalBytes": True, "ranges": [None, "bytes=4000-"], "resumed": [0, 4000],
                           "outcomes": ["interrupted", "complete"]}, inputs=(FIXTURE,))
def same_source(work):
    with Lab(work) as lab:
        with Mirror(lab.root, faults={APP: [("cut", 4000)]}) as mirror:
            attempts = app(lab.acquire("resumed.json", mirror))
            ranges = [wanted for path, _, wanted in mirror.requests if path.endswith(APP)]
        with Mirror(lab.root) as mirror:
            lab.acquire("fresh.json", mirror, store="fresh")
        return {"attempts": attempts, "ranges": ranges, "resumed": [item["resumed"] for item in attempts],
                "outcomes": [item["outcome"] for item in attempts],
                "equalBytes": bytes_of(lab, "store") == bytes_of(lab, "fresh")}


@ticket.contrasting("Change the source between the two requests: another revision at the same address, or another "
                    "address.",
                    expected="The partial range is discarded, and only a fresh object with the locked digest counts.",
                    require={
                        "otherRevision": {"state": "unresolved", "outcomes": ["interrupted", "content-mismatch"],
                                          "resumed": [0, 0], "discarded": [0, 4000], "partialKept": False},
                        "otherAddress": {"state": "complete", "outcomes": ["interrupted", "complete"],
                                         "resumed": [0, 0], "discarded": [0, 4000], "partialKept": False}},
                    inputs=(FIXTURE,))
def changed_source(work):
    result = {}
    with Lab(work) as lab:
        root = lab.copy("other")
        (root / APP).write_bytes((root / APP).read_bytes()[::-1])  # as long as the locked object
        with Mirror(lab.root, faults={APP: [("cut", 4000)]}) as mirror:
            lab.acquire("begun.json", mirror, attempts=1, store="otherRevision")
            mirror.root = root
            second = lab.acquire("other-revision.json", mirror, attempts=1, store="otherRevision")
        with Mirror(lab.root, faults={APP: [("cut", 4000)]}) as first, Mirror(lab.root) as other:
            begun = lab.acquire("begun-again.json", first, attempts=1, store="otherAddress")
            third = lab.acquire("other-address.json", other, attempts=1, store="otherAddress", mirror=other)
        for name, report in (("otherRevision", second), ("otherAddress", third)):
            attempts = app(begun) + app(report)
            result[name] = {"state": observation(report, "image:core/app")["state"],
                            "outcomes": [item["outcome"] for item in attempts],
                            "resumed": [item["resumed"] for item in attempts],
                            "discarded": [item["discarded"] for item in attempts],
                            "partialKept": any(lab.store(name).partial.iterdir())}
    return result
