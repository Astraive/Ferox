"""OSB-061: input, scratch and result areas are apart before anything is written."""
import os
import stat

import evidence
from lab import FIXTURE as MIRROR, Lab as InputLab
from small_build import FIXTURE, Lab
from ferox_image import workspace
from ferox_image.admit import admit, publish

ticket = evidence.Ticket(
    "OSB-061", "Workspace layout receipt",
    limits=("Modes do not bind root. scripts/build-iso.sh also mounts the packages read-only in every stage, and the "
            "prepared root read-only while the image is made; the image workflow builds that way.",))


def writable(directory) -> list[str]:
    return sorted(path.name for path in directory.rglob("*")
                  if path.is_file() and stat.S_IMODE(path.stat().st_mode) & 0o222)


@ticket.reference("Open two jobs for one lock in one WORK, and admit the inputs of each.",
                  expected="The output and scratch roots are distinct while admitted inputs stay read-only.",
                  require={"sameJob": True, "distinctScratch": True, "distinctOutputs": True, "shared": [],
                           "writableInputs": [[], []]}, inputs=(FIXTURE, MIRROR))
def two_workspaces(work):
    with Lab(work) as lab, InputLab(work) as inputs:
        store = inputs.fill()
        parts = {"lock": inputs.lock.identity}
        jobs = [workspace.open_job(lab.work, parts, resume=False) for _ in range(2)]
        outputs = [workspace.lay_out(lab.repository, lab.work, lab.root / name)["output"] for name in ("one", "two")]
        for job in jobs:
            publish(admit(inputs.lock, store), store, job.directory / "inputs")
        areas = [{path for path in (job.directory, *job.directory.rglob("*"))} for job in jobs]
        return {"sameJob": jobs[0].identity == jobs[1].identity, "distinctScratch": jobs[0].directory != jobs[1].directory,
                "distinctOutputs": outputs[0] != outputs[1], "shared": sorted(map(str, areas[0] & areas[1])),
                "writableInputs": [writable(job.directory / "inputs") for job in jobs]}


@ticket.contrasting("Ask for a result inside of WORK, a WORK inside of the result, and a result that a link leads into WORK.",
                    expected="Reject setup before the first generated file.",
                    require={"refused": {name: ["overlapping-paths"] for name in ("resultInWork", "workInResult", "throughLink")},
                             "written": []}, inputs=(FIXTURE,))
def overlapping_paths(work):
    with Lab(work) as lab:
        os.symlink(lab.work, lab.root / "link")
        before = sorted(lab.root.rglob("*"))
        pairs = {"resultInWork": (lab.work, lab.work / "image"), "workInResult": (lab.root / "image/work", lab.root / "image"),
                 "throughLink": (lab.work, lab.root / "link/image")}
        refused = {name: [item["code"] for item in evidence.refusals(
            lambda pair=pair: workspace.lay_out(lab.repository, *pair))] for name, pair in pairs.items()}
        return {"refused": refused, "written": [str(path) for path in sorted(lab.root.rglob("*")) if path not in before]}
