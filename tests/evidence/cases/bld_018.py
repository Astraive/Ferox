"""BLD-018: work of a stopped build is not taken for a result, and not reused for other inputs."""
import evidence
from small_build import FIXTURE, Lab

ticket = evidence.Ticket("BLD-018", "Interrupted build and its successor",
                         limits=("Miniature builds with the job and promotion code of scripts/build-iso.sh.",))


def other_lock(lock):
    lock["packages"][-1]["digest"] = "sha256:" + "9" * 64


@ticket.reference("Kill a build in its assembly, and run it again with the same lock.",
                  expected="The new run is whole. The unfinished assembly is distinguishable, kept as a log only.",
                  require={"first": "killed", "outputAfterFirst": [], "again": "whole",
                           "leftAfterFirst": [{"stages": ["build", "inputs", "root"], "completed": ["inputs", "prepare"], "logs": []}]},
                  inputs=(FIXTURE,))
def same_lock(work):
    with Lab(work) as lab:
        first = lab.run("image", "--resume", "--stop", "in-build")
        left, files = lab.jobs(), lab.files("image")
        again = lab.run("image", "--resume")
        return {"first": first["ended"], "leftAfterFirst": left, "outputAfterFirst": files, "again": again["ended"],
                "trace": again["trace"]}


@ticket.contrasting("Kill a build in its assembly, change the digest of one locked package, and run it again.",
                    expected="It builds fresh. The earlier work keeps its record and log, and nothing of it is reused or promoted.",
                    require={"again": "whole", "stagesRun": ["stage inputs", "stage prepare", "stage build"], "resumed": False,
                             "newDigestInImage": True,
                             "earlierJob": {"stages": [], "completed": ["inputs", "prepare"], "logs": ["stopped-assembly-1.log"]}},
                    inputs=(FIXTURE,))
def another_lock(work):
    with Lab(work) as lab:
        lab.run("image", "--resume", "--stop", "in-build")
        lab.change_lock(other_lock)
        again = lab.run("image", "--resume")
        return {"again": again["ended"], "stagesRun": [line for line in again["trace"] if line.startswith("stage")],
                "resumed": lab.receipt("image")["resumed"], "earlierJob": lab.jobs()[0],
                "newDigestInImage": "9" * 64 in (lab.root / "image/image.bin").read_text()}
