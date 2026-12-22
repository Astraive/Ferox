"""OSB-043: the order of the mirrors changes the route and nothing else."""
import evidence
from lab import CORE, EXTRA, FIXTURE, LEAF, NEXT_CORE, Lab, reasons, tries
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-043", "Mirror reorder comparison", limits=("Two local servers. No public mirror was asked.",))


@ticket.reference("Resolve the same lock with two mirror orders. One mirror lacks the leaf package.",
                  expected="Only the observations differ.",
                  require={"differs": ["observations"], "states": ["complete", "complete"],
                           "leaf": [[["first/" + LEAF, "not-found"], ["second/" + LEAF, "complete"]],
                                    [["second/" + LEAF, "complete"]]]}, inputs=(FIXTURE,))
def two_orders(work):
    with Lab(work) as lab:
        root = lab.copy("without-leaf")
        (root / LEAF).unlink()
        with Mirror(root) as first, Mirror(lab.root) as second:
            reports = [lab.acquire(f"{name}.json", *order, store=name, first=first, second=second)
                       for name, order in (("first-second", (first, second)), ("second-first", (second, first)))]
    return {"states": [report["state"] for report in reports], "leaf": [tries(report, "image:core/leaf")
                                                                        for report in reports],
            "differs": [key for key in reports[0] if reports[0][key] != reports[1][key]]}


@ticket.contrasting("Withdraw the locked snapshot from every mirror. All of them have the next day's catalog.",
                    expected="No plan is made, and no newer object is asked for.",
                    require={"plan": None, "packagesRequested": 0, "unresolved": [
                        {"code": "unavailable-catalog", "path": "/snapshot/indexes/0", "subject": "index:core",
                         "related": []},
                        {"code": "unavailable-catalog", "path": "/snapshot/indexes/1", "subject": "index:extra",
                         "related": []}]}, inputs=(FIXTURE,))
def withdrawn_everywhere(work):
    with Lab(work) as lab:
        root = lab.copy("withdrawn")
        for path in (CORE, EXTRA):
            for file in (root / path).iterdir():
                file.unlink()
        aliases = {"repos/last": "repos/2026/01/03"}
        with Mirror(root, aliases) as first, Mirror(root, aliases) as second:
            report = lab.acquire("withdrawn.json", first, second, first=first, second=second)
            return {"plan": report["plan"], "unresolved": reasons(report), "stillOffered": (root / NEXT_CORE
                                                                                           / "core.db").is_file(),
                    "packagesRequested": first.count(".pkg.tar") + second.count(".pkg.tar")}
