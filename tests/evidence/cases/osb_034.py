"""OSB-034: a snapshot index is read by its pinned digest."""
import evidence
from lab import CORE, FIXTURE, NEXT_CORE, Lab, observation, reasons
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-034", "Index lookup transcript",
    limits=("One made-up snapshot with two repositories, served on this computer.",))


@ticket.reference("Resolve a package from a local index that has the requested revision.",
                  expected="The exact storage locator and source of the package.",
                  require={"index": "sha256:799da085417a135a6520ce53660d6590a01fa8f10994fe78645ffb933a558fa6",
                           "entry": "core: app-2.0-1",
                           "locator": "https://archive.example.invalid/repos/2026/01/02/core/os/x86_64/"
                                      "app-2.0-1-x86_64.pkg.tar",
                           "source": "mirror/repos/2026/01/02/core/os/x86_64/app-2.0-1-x86_64.pkg.tar"},
                  inputs=(FIXTURE,))
def requested_revision(work):
    with Lab(work) as lab, Mirror(lab.root) as mirror:
        report = lab.acquire("lookup.json", mirror)
    app = next(item for item in report["plan"]["objects"] if "image:core/app" in item["users"])
    return {"index": observation(report, "index:core")["digest"], "entry": app["entry"], "locator": app["locator"],
            "digest": app["digest"], "source": observation(report, "image:core/app")["attempts"][-1]["source"]}


@ticket.contrasting("Offer the next day's index in place of the requested one.",
                    expected="Unavailable revision, without a look at the newer candidate.",
                    require={"unresolved": [{"code": "unavailable-revision", "path": "/snapshot/indexes/0",
                                             "subject": "index:core", "related": []}],
                             "plan": None, "packagesRequested": 0}, inputs=(FIXTURE,))
def newer_index(work):
    with Lab(work) as lab:
        root = lab.copy("newer")
        (root / CORE / "core.db").write_bytes((root / NEXT_CORE / "core.db").read_bytes())
        with Mirror(root) as mirror:
            report = lab.acquire("newer.json", mirror)
            attempt = observation(report, "index:core")["attempts"][-1]
            return {"requested": lab.lock.snapshot.indexes[0].digest, "offered": attempt["detail"],
                    "unresolved": reasons(report), "plan": report["plan"],
                    "packagesRequested": mirror.count(".pkg.tar")}
