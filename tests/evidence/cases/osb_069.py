"""OSB-069: a stopped build goes on only after its last whole stage."""
import evidence
from small_build import FIXTURE, Lab

ticket = evidence.Ticket(
    "OSB-069", "Checkpoint transition trace",
    limits=("Miniature builds with the job code of scripts/build-iso.sh. The image workflow stops and continues a whole "
            "build. A build that went on after a stop says so in its receipt, and never counts as a clean one.",))


@ticket.reference("Kill a build right after a stage was recorded, for each boundary, and go on with it.",
                  expected="Resume only at its documented successor.",
                  require={"after-inputs": {"next": "prepare", "stagesRun": ["prepare", "build"], "resumed": True},
                           "after-prepare": {"next": "build", "stagesRun": ["build"], "resumed": True}}, inputs=(FIXTURE,))
def after_a_stage(work):
    seen, traces = {}, {}
    for point in ("after-inputs", "after-prepare"):
        with Lab(work) as lab:
            lab.run("image", "--resume", "--stop", point)
            seen[point] = resumed(lab)
            traces[point] = seen[point].pop("trace")
    return {**seen, "traces": traces}


def resumed(lab) -> dict:
    trace = lab.run("image", "--resume")["trace"]
    return {"next": trace[0].rpartition("next: ")[2], "stagesRun": [line[6:] for line in trace if line.startswith("stage ")],
            "resumed": lab.receipt("image")["resumed"], "trace": trace}


@ticket.contrasting("Kill a build midway through its assembly; in a second try, also change what a finished stage left.",
                    expected="Rebuild the incomplete unit and ignore its partial files.",
                    require={"midway": {"stagesRun": ["build"], "partialFilesInImage": False, "sameAsWhole": True},
                             "changedStage": {"stagesRun": ["prepare", "build"], "sameAsWhole": True}}, inputs=(FIXTURE,))
def midway(work):
    with Lab(work) as lab:
        lab.run("whole")
        whole = (lab.root / "whole/image.bin").read_bytes()
        lab.run("image", "--resume", "--stop", "in-build")
        first = resumed(lab)
        image = (lab.root / "image/image.bin").read_bytes()
        result = {"midway": {"stagesRun": first["stagesRun"], "partialFilesInImage": b"unfinished" in image,
                             "sameAsWhole": image == whole}}
    with Lab(work) as lab:
        lab.run("image", "--resume", "--stop", "in-build")
        (next(lab.work.glob("job-*")) / "root/motd").write_text("Changed after the stage was complete.\n")
        second = resumed(lab)
        result["traces"] = {"midway": first["trace"], "changedStage": second["trace"]}
        result["changedStage"] = {"stagesRun": second["stagesRun"],
                                  "sameAsWhole": (lab.root / "image/image.bin").read_bytes() == whole}
        return result
