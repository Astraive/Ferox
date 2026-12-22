"""OSB-037: another mirror may only supply the same object."""
import evidence
from lab import FIXTURE, LEAF, NEWER_LEAF, Lab, observation, tries
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-037", "Mirror attempt record",
    limits=("Two local servers stand for a primary and an approved alternate. No public mirror is approved here.",))


@ticket.reference("Let the primary fail for one object that the alternate has with identical bytes.",
                  expected="Both attempts are on record, with the identity of the object that survived.",
                  require={"tries": [["primary/" + LEAF, "unreachable"], ["primary/" + LEAF, "unreachable"],
                                     ["alternate/" + LEAF, "complete"]], "lockedIdentity": True, "state": "complete"},
                  inputs=(FIXTURE,))
def outage(work):
    with Lab(work) as lab, Mirror(lab.root, faults={LEAF: [503] * 2}) as primary, Mirror(lab.root) as alternate:
        report = lab.acquire("outage.json", primary, alternate, attempts=2, primary=primary, alternate=alternate)
    leaf = observation(report, "image:core/leaf")
    locked = next(package.digest for package in lab.lock.packages if package.key == "image:core/leaf")
    return {"state": report["state"], "tries": tries(report, "image:core/leaf"), "digest": leaf["digest"],
            "lockedIdentity": leaf["attempts"][-1]["detail"] == locked}


@ticket.contrasting("Let the alternate have a newer leaf only: under its own name, or under the locked name.",
                    expected="The input stays unresolved, with the reasons of both mirrors.",
                    require={
                        "codes": {"newerName": "unavailable-object", "lockedName": "content-mismatch"},
                        "tries": {"newerName": [["primary/" + LEAF, "unreachable"], ["alternate/" + LEAF, "not-found"]],
                                  "lockedName": [["primary/" + LEAF, "unreachable"],
                                                 ["alternate/" + LEAF, "content-mismatch"]]},
                        "newerRequested": 0}, inputs=(FIXTURE,))
def newer_only(work):
    result = {"codes": {}, "tries": {}, "messages": {}, "newerRequested": 0}
    with Lab(work) as lab:
        for name in ("newerName", "lockedName"):
            root = lab.copy(name)
            (root / LEAF).unlink()
            if name == "lockedName":
                (root / LEAF).write_bytes((root / NEWER_LEAF).read_bytes())
            with Mirror(lab.root, faults={LEAF: [503]}) as primary, Mirror(root) as alternate:
                report = lab.acquire(f"{name}.json", primary, alternate, attempts=1, store=name + "-store",
                                     primary=primary, alternate=alternate)
                reason, = report["unresolved"]
                result["codes"][name], result["messages"][name] = reason["code"], reason["message"]
                result["tries"][name] = tries(report, "image:core/leaf")
                result["newerRequested"] += alternate.count("leaf-2-1-x86_64.pkg.tar")
    return result
