"""BLD-006: builds that run at the same time stay apart, and a stopped one is never available."""
import evidence
from small_build import FIXTURE, Lab

ticket = evidence.Ticket(
    "BLD-006", "Two concurrent small builds",
    limits=("Miniature builds with the job and promotion code of scripts/build-iso.sh. The image workflow runs the whole "
            "build again beside the first one's result, and stops two others.",))


@ticket.reference("Run two builds of different profiles in one WORK, each waiting inside its assembly for the other.",
                  expected="Each result is its own, and nothing is written outside of WORK and the two outputs.",
                  require={"ended": ["whole", "whole"], "ownText": [True, True], "sameJob": False,
                           "places": ["first", "meeting", "second"], "jobsLeft": []}, inputs=(FIXTURE,))
def two_at_once(work):
    with Lab(work) as lab:
        (lab.root / "meeting").mkdir()
        first = lab.start("first", "--meet", str(lab.root / "meeting"))
        while not (lab.root / "meeting/first").exists():
            assert first.poll() is None, first.stdout.read()
        lab.change("image/profile/motd", lambda text: text.replace("Welcome", "Greetings"))
        second = lab.start("second", "--meet", str(lab.root / "meeting"))
        ended = [lab.outcome(process)["ended"] for process in (first, second)]
        text = [(lab.root / name / "image.bin").read_text() for name in ("first", "second")]
        return {"ended": ended, "ownText": ["Welcome" in text[0], "Greetings" in text[1]],
                "sameJob": lab.receipt("first")["job"] == lab.receipt("second")["job"],
                "places": lab.places(), "jobsLeft": lab.jobs(), "files": lab.files("first")}


@ticket.contrasting("Kill one of two builds when its result is whole but not promoted.",
                    expected="Only the complete candidate is available; the other has no output.",
                    require={"ended": ["killed", "whole"], "available": {"first": [], "second": [
                        "SHA256SUMS", "image.bin", "receipt.json"]}, "places": [".first.part-*", "second"]},
                    inputs=(FIXTURE,))
def one_interrupted(work):
    with Lab(work) as lab:
        ended = [lab.run("first", "--stop", "before-promotion")["ended"], lab.run("second")["ended"]]
        return {"ended": ended, "available": {name: lab.files(name) for name in ("first", "second")}, "places": lab.places()}
