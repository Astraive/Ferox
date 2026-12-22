"""OSB-042: two runs that need the same object at the same time share one transfer."""
import evidence
from lab import APP, FIXTURE, Lab, observation
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-042", "Concurrent acquisition timeline",
    limits=("The two consumers are two processes of scripts/acquire-image-inputs.py with one store directory.",
            "The lock is flock(2); a store on a network file system was not tried."))


def two_consumers(lab, mirror, end_first: bool) -> dict:
    """Let the second start while the first is halfway. Then end the first, or let it go on."""
    timeline = []
    first = lab.consumer("first", mirror)
    mirror.held.wait(60)
    lab.wait_for_partial(observation_digest(lab), 4000)
    timeline.append("first: has 4000 of 10240 bytes")
    second = lab.consumer("second", mirror)
    timeline.append("second: " + second.wait_for("waiting for another reader of app-2.0-1-x86_64.pkg.tar"))
    if end_first:
        first.process.kill()
        timeline.append(f"first: ended by signal {-first.process.wait(60)}")
    mirror.release.set()
    result = {"timeline": timeline, "exits": [first.process.wait(60), second.process.wait(60)]}
    for consumer in (first, second):
        report = consumer.report()
        app = report and observation(report, "image:core/app")
        result[consumer.name] = app and {"digest": app["digest"], "state": app["state"], "attempts": [
            {key: attempt[key] for key in ("source", "outcome", "received", "resumed")} for attempt in app["attempts"]]}
    return result | {"transfers": [[status, wanted] for path, status, wanted in mirror.requests if path.endswith(APP)]}


def observation_digest(lab) -> str:
    return next(package.digest for package in lab.lock.packages if package.key == "image:core/app")


@ticket.reference("Request a common archive from two independent consumers.",
                  expected="Both receive the same staged identity, and the archive was transferred once.",
                  require={"sameIdentity": True, "transfers": [[200, None]], "exits": [0, 0]}, inputs=(FIXTURE,))
def shared_archive(work):
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [("hold", 4000)]}) as mirror:
        result = two_consumers(lab, mirror, end_first=False)
        return result | {"sameIdentity": result["first"]["digest"] == result["second"]["digest"]
                         and result["first"]["state"] == result["second"]["state"] == "complete"}


@ticket.contrasting("End the first consumer before the object is complete.",
                    expected="The other completes the object itself and never uses the fragment as an object.",
                    require={"exits": [-9, 0], "lockedIdentity": True,
                             "transfers": [[200, None], [206, "bytes=4000-"]]},
                    inputs=(FIXTURE,))
def ended_consumer(work):
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [("hold", 4000)]}) as mirror:
        result = two_consumers(lab, mirror, end_first=True)
        stored = lab.store().objects / observation_digest(lab).partition(":")[2]
        return result | {"lockedIdentity": "sha256:" + evidence.sha256(stored.read_bytes()).hexdigest()
                         == observation_digest(lab)}
