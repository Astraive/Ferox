"""OSB-251: the clock and the language of the builder leave no trace in an image."""
import subprocess
import time

import evidence
from two_jobs import INPUTS, LIMIT, Job, compared, save, write

ticket = evidence.Ticket("OSB-251", "Ambient variation report", limits=(
    LIMIT, "The packer and the writer see another clock through a small library. In the image workflow, tests/image/check_isolation.sh sets the "
    "clock of the computer nine days ahead for a second build of the whole image, with another time zone and language."))
CLOCKS = 1_800_000_000, 1_930_000_000


def ambients(work):
    shim = work / "clock.so"
    subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", shim, work / "small-medium/clock.c"], check=True)
    common = {"LD_PRELOAD": str(shim)}
    return shim, ({**common, "FEROX_TEST_CLOCK": str(CLOCKS[0]), "TZ": "America/New_York", "LC_ALL": "C"},
                  {**common, "FEROX_TEST_CLOCK": str(CLOCKS[1]), "TZ": "Asia/Tokyo", "LC_ALL": "tr_TR.UTF-8"})


@ticket.reference("Pack and write the same inputs under two clocks four years apart, in two time zones and languages, with one declared time.",
                  expected="Compare the final images for exact equality.",
                  require={"verdict": "reproduced", "sameBytes": True, "clocksSeen": [str(clock) for clock in CLOCKS]}, inputs=INPUTS)
def two_surroundings(work):
    shim, settings = ambients(work)
    seen, jobs = [], []
    for number, ambient in enumerate(settings):
        seen.append(subprocess.run(["date", "+%s"], check=True, capture_output=True, text=True, env={"PATH": "/usr/bin", **ambient}
                                   ).stdout.strip())
        jobs.append(Job(work, f"job-{number}"))
        save(work, f"receipt-{number}.json", jobs[-1].build(ambient=ambient))
    shim.unlink()
    report = compared(*jobs)
    return {"verdict": report["verdict"], "sameBytes": report["identicalBytes"], "clocksSeen": seen,
            "settings": [{name: value for name, value in ambient.items() if name != "LD_PRELOAD"} for ambient in settings],
            "images": [build["image"] for build in report["builds"]]}


@ticket.contrasting("Let a hook of the build write the time of the builder's clock into one file.",
                    expected="Name the affected generated entry and field.",
                    require={"verdict": "nondeterministic", "firstLayer": "root-entry",
                             "entries": [{"path": "usr/lib/built-at", "fields": ["digest"], "stage": "the fixture's hook"}]}, inputs=INPUTS)
def clock_in_a_file(work):
    jobs = Job(work, "one"), Job(work, "two")
    for job in jobs:
        job.build(change_root=lambda root: write(root, "usr/lib/built-at", str(time.time_ns()).encode()))
    report = compared(*jobs)
    return {"verdict": report["verdict"], "firstLayer": report["firstLayer"],
            "entries": [{"path": row["path"], "fields": sorted(row["fields"]), "stage": report["root"]["first"]["stage"]}
                        for row in report["layers"]["root-entry"]]}
