"""OSB-026: each input class has its digest algorithms and their exact lengths."""
import evidence
from ferox_image.lock import DIGESTS, decode

ticket = evidence.Ticket(
    "OSB-026", "Digest format fixture",
    limits=("This checks how digests are written. Comparing them with file content is OSB-044.",))
LOCK = "tests/evidence/fixtures/input-lock.json"


@ticket.reference("Decode object references under the accepted integrity policy.",
                  expected="Retain the algorithm and exact digest in its canonical form.",
                  require={"kept": True, "policy": {"recipe": {"git-sha1": 40, "git-sha256": 64},
                                                    "operation": {"sha256": 64}, "index": {"sha256": 64},
                                                    "artifact": {"sha256": 64}, "package": {"sha256": 64}}},
                  inputs=(LOCK,))
def exact_digest(work):
    written = "sha256:" + evidence.sha256(b"an object").hexdigest()
    data = evidence.changed(work / "input-lock.json", "digest.json",
                            lambda lock: lock["packages"][3].update(digest=written))
    read = decode(data).packages[3]
    return {"object": read.key, "digest": read.digest, "kept": read.digest == written, "policy": DIGESTS}


@ticket.contrasting("Truncate the digest by one character; use another algorithm; use uppercase.",
                    expected="Report the affected object rather than accepting a short prefix.",
                    require={
                        "truncated": [{"code": "wrong-digest-length", "path": "/packages/3/digest",
                                       "subject": "image:core/app", "related": []}],
                        "otherAlgorithm": [{"code": "unsupported-digest-algorithm", "path": "/packages/3/digest",
                                            "subject": "image:core/app", "related": []}],
                        "uppercase": [{"code": "invalid-digest", "path": "/packages/3/digest",
                                       "subject": "image:core/app", "related": []}],
                    }, inputs=(LOCK,))
def malformed_digest(work):
    digests = {"truncated": "sha256:" + "a" * 63, "otherAlgorithm": "md5:" + "a" * 32,
               "uppercase": "sha256:" + "A" * 64}
    return {name: evidence.refusals(lambda: decode(evidence.changed(
        work / "input-lock.json", f"{name}.json", lambda lock: lock["packages"][3].update(digest=digest))))
        for name, digest in digests.items()}
