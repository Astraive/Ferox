"""BLD-002: a moved catalog alias changes nothing, and nothing takes the place of a missing object."""
import evidence
from lab import APP, CORE, FIXTURE, NEXT_CORE, Lab, identities, reasons
from mirror import Mirror

ticket = evidence.Ticket(
    "BLD-002", "Manifest of materialized inputs",
    limits=("The archive is made up and served on this computer. check-image-inputs.yml materializes the real lock.",
            "Complete means that the locked bytes are there. Whether to trust them is BLD-003."))


@ticket.reference("Materialize one lock twice, while the archive's \"last\" link moves to the next day's catalog.",
                  expected="Both complete runs accept the same object identities, and none comes from the link.",
                  require={"states": ["complete", "complete"], "sameIdentities": True, "samePlan": True,
                           "readThroughAlias": 0, "newerObjectsRead": 0}, inputs=(FIXTURE,))
def moved_alias(work):
    with Lab(work) as lab:
        reports, requests = [], []
        for number, day in enumerate(("2026/01/02", "2026/01/03")):
            with Mirror(lab.root, aliases={"repos/last": f"repos/{day}"}) as mirror:
                reports.append(lab.acquire(f"run-{number + 1}.json", mirror, store=f"store-{number}"))
                requests += [path for path, _, _ in mirror.requests]
        return {"lock": lab.lock.identity, "states": [report["state"] for report in reports],
                "accepted": identities(reports[1]),
                "sameIdentities": identities(reports[0]) == identities(reports[1]),
                "samePlan": reports[0]["plan"] == reports[1]["plan"],
                "readThroughAlias": sum("/last/" in path for path in requests),
                "newerObjectsRead": sum("/01/03/" in path for path in requests)}


@ticket.contrasting("Let the locked address itself answer with the next day's catalog.",
                    expected="Materialization stops before any object is looked for.",
                    require={"state": "unresolved", "plan": None, "objectsRequested": 0,
                             "unresolved": [{"code": "unavailable-revision", "path": "/snapshot/indexes/0",
                                             "subject": "index:core", "related": []}]}, inputs=(FIXTURE,))
def changed_catalog(work):
    with Lab(work) as lab:
        root = lab.copy("changed")
        (root / CORE / "core.db").write_bytes((root / NEXT_CORE / "core.db").read_bytes())
        with Mirror(root) as mirror:
            report = lab.acquire("changed.json", mirror)
            return {"state": report["state"], "plan": report["plan"], "unresolved": reasons(report),
                    "objectsRequested": mirror.count(".pkg.tar")}


@ticket.contrasting("Remove one locked object from the archive.",
                    expected="A precise no-candidate result for that object. The others keep their identities.",
                    require={"state": "unresolved", "missing": ["image:core/app"],
                             "unresolved": [{"code": "unavailable-object", "path": "/packages/3",
                                             "subject": "image:core/app", "related": []}]}, inputs=(FIXTURE,))
def removed_object(work):
    with Lab(work) as lab:
        root = lab.copy("incomplete")
        (root / APP).unlink()
        with Mirror(root) as mirror:
            report = lab.acquire("removed.json", mirror)
        return {"state": report["state"], "unresolved": reasons(report), "accepted": identities(report),
                "missing": [item["users"][0] for item in report["observations"] if item["state"] != "complete"]}
