"""OSB-035: a capability is met by the provider that the lock names, or not at all."""
import evidence
from lab import CORE, FIXTURE, Lab, reasons
from make_input_mirror import index
from mirror import Mirror

from ferox_image.documents import sha256
from ferox_image.resolve import read_indexes

ticket = evidence.Ticket(
    "OSB-035", "Provider selection record",
    limits=("pacman compared the versions when the lock was made; they are not compared again.",
            "The contrasting lock pins an index without the provider, so that only the provider is missing."))


@ticket.reference("Offer two packages for the capability \"view\" that app needs.",
                  expected="The provider that the approved lock names wins.",
                  require={"selections": [{"consumer": "image:core/app", "need": "view", "provider": "core/view-basic",
                                           "notUsed": ["extra/view-fancy"]}], "alternativeRequested": 0},
                  inputs=(FIXTURE,))
def two_providers(work):
    with Lab(work) as lab, Mirror(lab.root) as mirror:
        report = lab.acquire("selection.json", mirror)
        return {"state": report["state"], "selections": report["plan"]["selections"],
                "alternativeRequested": mirror.count("view-fancy-7-1-x86_64.pkg.tar")}


@ticket.contrasting("Take the named provider out of the index and the archive, and keep the alternative.",
                    expected="An unresolved provider. The alternative is named and not used.",
                    require={"unresolved": [
                        {"code": "unresolved-provider", "path": "/packages/3/requires", "subject": "image:core/app",
                         "related": ["extra/view-fancy"]},
                        {"code": "no-candidate", "path": "/packages/5", "subject": "image:core/view-basic",
                         "related": []}], "packagesRequested": 0}, inputs=(FIXTURE,))
def withdrawn_provider(work):
    with Lab(work) as lab:
        root = lab.copy("withdrawn")
        (root / CORE / "view-basic-1.1-2-x86_64.pkg.tar").unlink()
        entries = read_indexes(lab.lock.snapshot, {item.repository: (root / f"repos/2026/01/02/{item.repository}/os/"
                                                                     f"x86_64/{item.repository}.db").read_bytes()
                                                   for item in lab.lock.snapshot.indexes})["core"]
        data = index([{"fields": {key.strip("%"): values for key, values in fields.items()}}
                      for name, fields in entries.items() if name != "view-basic"])
        (root / CORE / "core.db").write_bytes(data)
        lock = lab.locked("withdrawn.lock.json",
                          lambda lock: lock["snapshot"]["indexes"][0].update(digest=sha256(data)))
        with Mirror(root) as mirror:
            report = lab.acquire("withdrawn.json", mirror, lock=lock)
            return {"state": report["state"], "unresolved": reasons(report),
                    "packagesRequested": mirror.count(".pkg.tar")}
