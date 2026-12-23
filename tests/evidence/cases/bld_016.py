"""BLD-016: a full, an empty and a damaged cache lead to the same inputs or to none."""
import json

import evidence
from lab import FIXTURE, Lab, reasons
from mirror import Mirror
from ferox_image.admit import admit, check, publish

ticket = evidence.Ticket(
    "BLD-016", "Cache hit and miss comparison",
    limits=("The archive is made up. The build receipt of the real image counts its objects from the store and from the "
            "network, and the image workflow builds a second time from the first build's store.",))


def origins(report) -> dict[str, int]:
    """The number of objects that the store had, and of those that were fetched, as the build receipt counts them."""
    first = [one["attempts"][0] for one in report["observations"] if one["state"] == "complete"]
    hits = sum(one["source"] == "store" and one["outcome"] == "complete" for one in first)
    return {"hit": hits, "miss": len(first) - hits}


@ticket.reference("Materialize one lock with an empty store, and again with the store that this filled.",
                  expected="Both runs have the same verified input list.",
                  require={"empty": {"hit": 0, "miss": 10}, "filled": {"hit": 10, "miss": 0}, "sameInputs": True, "sameFiles": True},
                  inputs=(FIXTURE,))
def empty_and_filled(work):
    with Lab(work) as lab, Mirror(lab.root) as mirror:
        reports, files, inputs = [], [], []
        for name in ("empty", "filled"):
            reports.append(lab.acquire(f"{name}.json", mirror))
            publish(admit(lab.lock, lab.store()), lab.store(), lab.stores / name)
            files.append({path: digest for path, digest in evidence.digests(lab.stores / name).items()})
            inputs.append(json.loads((lab.stores / name / "admission.json").read_bytes())["inputs"])
        return {"empty": origins(reports[0]), "filled": origins(reports[1]), "sameInputs": inputs[0] == inputs[1],
                "sameFiles": files[0] == files[1], "inputs": len(inputs[0])}


@ticket.contrasting("Damage one cached object. Go on without a network, then with one.",
                    expected="Damaged bytes never count as the object, and nothing incomplete becomes work.",
                    require={"offline": ["content-mismatch"], "inputDirectory": False, "online": {"hit": 9, "miss": 1},
                             "check": []}, inputs=(FIXTURE,))
def damaged(work):
    with Lab(work) as lab:
        lab.fill()
        file = lab.file("image:core/app")
        file.chmod(0o644)
        file.write_bytes(b"damaged")
        admission = admit(lab.lock, lab.store())
        refused = evidence.refusals(lambda: publish(admission, lab.store(), lab.stores / "inputs"))
        made = (lab.stores / "inputs").exists()
        offline = lab.acquire("offline.json")
        with Mirror(lab.root) as mirror:
            online = lab.acquire("online.json", mirror)
        publish(admit(lab.lock, lab.store()), lab.store(), lab.stores / "inputs")
        return {"admission": refused, "offline": [item["code"] for item in reasons(offline)], "inputDirectory": made,
                "online": origins(online), "check": evidence.refusals(lambda: check(lab.lock, lab.stores / "inputs"))}
