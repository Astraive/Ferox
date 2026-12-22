"""OSB-040: a source gets a fixed number of attempts."""
import evidence
from lab import APP, FIXTURE, Lab, observation, reasons, tries
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-040", "Retry ledger",
    limits=("The pause between attempts is zero here. The command waits 2 and then 4 seconds.",
            "A silent connection ends after 30 seconds and a slow transfer after 30 minutes; neither was waited for."))


@ticket.reference("Fail one read, then answer, with three attempts allowed.",
                  expected="The number of attempts and the final success.",
                  require={"attempts": 2, "outcomes": ["unreachable", "complete"], "state": "complete"},
                  inputs=(FIXTURE,))
def transient_failure(work):
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [503]}) as mirror:
        report = lab.acquire("transient.json", mirror, attempts=3)
    app = tries(report, "image:core/app")
    return {"allowed": 3, "attempts": len(app), "outcomes": [outcome for _, outcome in app],
            "state": observation(report, "image:core/app")["state"]}


@ticket.contrasting("Fail every read for the whole budget. The source would answer the fourth.",
                    expected="It stops with the exact unresolved object, and does not try again.",
                    require={"attempts": 3, "requests": 3, "outcomes": ["unreachable"] * 3,
                             "unresolved": [{"code": "unavailable-object", "path": "/packages/3",
                                             "subject": "image:core/app", "related": []}]}, inputs=(FIXTURE,))
def exhausted_budget(work):
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [503] * 3}) as mirror:
        report = lab.acquire("exhausted.json", mirror, attempts=3)
        app = tries(report, "image:core/app")
        return {"allowed": 3, "attempts": len(app), "outcomes": [outcome for _, outcome in app],
                "requests": mirror.count("app-2.0-1-x86_64.pkg.tar"), "unresolved": reasons(report)}
