"""OSB-036: a missing object and a missing catalog are different results."""
import evidence
from lab import APP, CORE, FIXTURE, Lab, observation, reasons
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-036", "Acquisition result matrix", limits=("Local fixtures; every source is this computer.",))


@ticket.reference("Read a valid catalog and fetch an object that it lists.",
                  expected="The catalog entry that supplied the bytes.",
                  require={"catalog": "complete", "object": "complete", "entry": "core: app-2.0-1"},
                  inputs=(FIXTURE,))
def listed_object(work):
    with Lab(work) as lab, Mirror(lab.root) as mirror:
        report = lab.acquire("listed.json", mirror)
    app = next(item for item in report["plan"]["objects"] if "image:core/app" in item["users"])
    return {"catalog": observation(report, "index:core")["state"],
            "object": observation(report, "image:core/app")["state"], "entry": app["entry"], "catalogDigest": observation(report, "index:core")["digest"],
            "digest": app["digest"]}


@ticket.contrasting("Keep the entry and omit the object; then omit the catalog; then pin a catalog that is no index.",
                    expected="The object miss has its own class, apart from a catalog that cannot be had or read.",
                    require={
                        "objectOmitted": [{"code": "unavailable-object", "path": "/packages/3",
                                           "subject": "image:core/app", "related": []}],
                        "catalogOmitted": [{"code": "unavailable-catalog", "path": "/snapshot/indexes/0",
                                            "subject": "index:core", "related": []}],
                        "catalogUnreadable": [{"code": "unreadable-catalog", "path": "/snapshot/indexes",
                                               "subject": None, "related": []}]}, inputs=(FIXTURE,))
def three_misses(work):
    result = {}
    with Lab(work) as lab:
        for name, path, data in (("objectOmitted", APP, None), ("catalogOmitted", f"{CORE}/core.db", None),
                                 ("catalogUnreadable", f"{CORE}/core.db", b"not an index")):
            root, lock = lab.copy(name), None
            (root / path).unlink()
            if data:
                (root / path).write_bytes(data)
                pinned = "sha256:" + evidence.sha256(data).hexdigest()
                lock = lab.locked(f"{name}.lock.json",
                                  lambda lock: lock["snapshot"]["indexes"][0].update(digest=pinned))
            with Mirror(root) as mirror:
                result[name] = reasons(lab.acquire(f"{name}.json", mirror, store=name + "-store", lock=lock))
    return result
