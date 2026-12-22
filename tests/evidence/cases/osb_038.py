"""OSB-038: only a finished transfer adds to the complete objects."""
import evidence
from lab import APP, FIXTURE, Lab, observation, reasons
from mirror import Mirror

ticket = evidence.Ticket(
    "OSB-038", "Interrupted transfer trace",
    limits=("The server ends the connection by script. A crash of this computer was not tried; every later use of an "
            "object compares its digest again.",))


def places(lab, digest: str) -> dict:
    """Where bytes of the object are, by the store's two directories."""
    name, store = digest.partition(":")[2], lab.store()
    return {"complete": (store.objects / name).exists(), "partial": (store.partial / name).exists()}


@ticket.reference("Read an object to its announced end. Look at the store halfway and afterwards.",
                  expected="The object is available for verification only after the end.",
                  require={"halfway": {"complete": False, "partial": True},
                           "afterwards": {"complete": True, "partial": False}, "expected": 10240, "received": 10240},
                  inputs=(FIXTURE,))
def complete_stream(work):
    digest = "sha256:" + evidence.sha256((work / "input-mirror" / APP).read_bytes()).hexdigest()
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [("hold", 4000)]}) as mirror:
        halfway = {}

        def look():
            mirror.held.wait(60)
            lab.wait_for_partial(digest, 4000)
            halfway.update(places(lab, digest))
            mirror.release.set()

        with lab.beside(look):
            report = lab.acquire("complete.json", mirror)
        attempt = observation(report, "image:core/app")["attempts"][-1]
        return {"halfway": halfway, "afterwards": places(lab, digest), "expected": attempt["expected"],
                "received": attempt["received"], "outcome": attempt["outcome"]}


@ticket.contrasting("End the transfer after an initial byte range.",
                    expected="The expected and the received length are kept, and the object is not eligible.",
                    require={"outcome": "interrupted", "expected": 10240, "received": 4000, "state": "unresolved",
                             "afterwards": {"complete": False, "partial": True},
                             "unresolved": [{"code": "unavailable-object", "path": "/packages/3",
                                             "subject": "image:core/app", "related": []}]}, inputs=(FIXTURE,))
def cut_stream(work):
    digest = "sha256:" + evidence.sha256((work / "input-mirror" / APP).read_bytes()).hexdigest()
    with Lab(work) as lab, Mirror(lab.root, faults={APP: [("cut", 4000)]}) as mirror:
        report = lab.acquire("cut.json", mirror, attempts=1)
        app = observation(report, "image:core/app")
        return {"outcome": app["attempts"][-1]["outcome"], "expected": app["attempts"][-1]["expected"],
                "received": app["attempts"][-1]["received"], "state": app["state"],
                "afterwards": places(lab, digest), "unresolved": reasons(report)}
