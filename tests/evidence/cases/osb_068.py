"""OSB-068: a build may start with downloaded inputs. It may not start with work of another build."""
import copy
import json

import evidence
from lab import FIXTURE as MIRROR, Lab as Inputs
from mirror import Mirror
from small_build import FIXTURE as BUILD, Lab as Builds
from ferox_image.acquire import origins
from ferox_image.contents import pairing
from ferox_image.documents import sha256

ticket = evidence.Ticket(
    "OSB-068", "Warm-cache comparison",
    limits=("Miniature builds and a local mirror, with the acquisition, admission and job code of scripts/build-iso.sh. The receipt of each real "
            "build has the same two counts; one of the two builds that the image workflow compares can start from a saved store.",))
PAIR = "tests/evidence/fixtures/build-pair.json"


@ticket.reference("Acquire and admit the inputs of one lock with an empty store, and once more with the store that this filled.",
                  expected="Report different hit counts and the same admitted input set.",
                  require={"cold": {"fromStore": 0, "fetched": 10, "start": "cold"}, "warm": {"fromStore": 10, "fetched": 0, "start": "warm"}, "sameInputs": True, "admitted": True,
                           "pair": "eligible"}, inputs=(MIRROR, PAIR))
def empty_and_filled_store(work):
    with Inputs(work) as lab, Mirror(lab.root) as mirror:
        reports, admitted = [], []
        for name in ("cold", "warm"):
            reports.append(origins(lab.acquire(f"{name}.json", mirror)))
            admitted.append(lab.admit(f"{name}-admission.json"))
    receipts = json.loads((work / "build-pair.json").read_bytes())
    for receipt, counts in zip(receipts.values(), reports):
        receipt["inputs"]["objects"] = counts
    pair = pairing(*receipts.values())
    return {"cold": reports[0], "warm": reports[1], "sameInputs": admitted[0] == admitted[1],
            "admitted": not any(report["findings"] for report in admitted), "pair": pair["status"],
            "variance": pair["variance"]["inputsFromEarlierDownload"]}


@ticket.contrasting("Build once from nothing. Let a second build stop, and go on with what it left in its work directory.",
                    expected="Mark independence unproven even if payload bytes agree.",
                    require={"sameBytes": True, "status": "incomparable", "reasons": ["resumed-build"], "control": "eligible"}, inputs=(BUILD, PAIR))
def work_of_an_earlier_run(work):
    with Builds(work) as lab:
        lab.run("clean")
        lab.run("again")
        lab.run("image", "--resume", "--stop", "after-prepare")
        lab.run("image", "--resume")
        images = [sha256((lab.root / name / "image.bin").read_bytes()) for name in ("clean", "again", "image")]
        resumed = [lab.receipt(name)["resumed"] for name in ("clean", "again", "image")]
    receipts = json.loads((work / "build-pair.json").read_bytes())

    def pair(number: int) -> dict:
        first, second = copy.deepcopy(receipts["first"]), copy.deepcopy(receipts["second"])
        for receipt, index in ((first, 0), (second, number)):
            receipt["build"]["resumed"], receipt["image"]["sha256"] = resumed[index], images[index][7:]
        return pairing(first, second)
    warm = pair(2)
    return {"sameBytes": len(set(images)) == 1, "resumed": resumed, "status": warm["status"], "reasons": [row["code"] for row in warm["reasons"]],
            "control": pair(1)["status"]}
