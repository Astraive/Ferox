"""OSB-256: a discrepancy is closed by two new builds with the same bytes, never by an explanation."""
import evidence
from ferox_image import contents
from two_jobs import INPUTS, LIMIT, Job, compared, save, write

ticket = evidence.Ticket("OSB-256", "Before-and-after reproducibility dossier", limits=(
    LIMIT, "The discrepancy was made for this case: a hook that writes the entries of a directory in the order in which it got them."))
CORRECTION = "The hook sorts the entries by name."
OLDER = "the later comparison has a build that is not newer than the discrepancy"


def pair(work, names, listing, day):
    """Compare two jobs that finished on one day, an hour apart."""
    jobs = [Job(work, name) for name in names]
    for number, job in enumerate(jobs):
        job.build(change_root=lambda root, number=number: write(root, "usr/lib/index", listing(["beta", "alpha"][::1 - 2 * number])))
        job.receipt["finishedAt"] = f"2026-01-{day:02}T{number:02}:00:00Z"
        save(work, f"receipt-{job.name}.json", job.receipt)
    return compared(*jobs)


def as_given(entries):
    return "\n".join(entries).encode()


def corrected(entries):
    return "\n".join(sorted(entries)).encode()


@ticket.reference("Compare two jobs with the faulty hook. Correct it, and compare two new jobs.",
                  expected="Accept only byte-identical outputs with independent receipts.",
                  require={"before": ["nondeterministic", "usr/lib/index"], "outcome": "reproduced", "runs": 4, "correction": CORRECTION},
                  inputs=INPUTS)
def corrected_hook(work):
    before = pair(work, ("one", "two"), as_given, day=2)
    after = pair(work, ("three", "four"), corrected, day=3)
    result = contents.dossier(before, CORRECTION, after)
    return {"before": [result["before"]["verdict"], result["before"]["first"]["path"]], "outcome": result["outcome"],
            "runs": len({build["id"] for part in ("before", "after") for build in result[part]["builds"]}),
            "correction": result["correction"], "dossier": result}


@ticket.contrasting("Offer only the explanation; then a comparison that uses one build of the first; then two new builds that still differ; "
                    "then two equal builds that are older than the discrepancy, and two of which one is older.",
                    expected="Keep the reproducibility outcome open.",
                    require={"explanation": ["open", "nothing was built again after the correction"], "reused": "open",
                             "stillDiffers": ["open", "the later comparison is nondeterministic"], "older": ["open", OLDER], "oneOlder": ["open", OLDER]}, inputs=INPUTS)
def explanation_only(work):
    before = pair(work, ("one", "two"), as_given, day=2)
    again = Job(work, "again")
    again.build(change_root=lambda root: write(root, "usr/lib/index", as_given(["beta", "alpha"])))
    old = Job(work, "one")
    old.build(change_root=lambda root: write(root, "usr/lib/index", as_given(["beta", "alpha"])))
    reused = contents.dossier(before, CORRECTION, compared(old, again))
    alone = contents.dossier(before, CORRECTION, None)
    differs = contents.dossier(before, CORRECTION, pair(work, ("five", "six"), as_given, day=3))
    old_pair = pair(work, ("seven", "eight"), corrected, day=1)
    older = contents.dossier(before, CORRECTION, old_pair)
    new_pair = pair(work, ("nine", "ten"), corrected, day=3)
    mixed = contents.dossier(before, CORRECTION, new_pair | {"builds": [old_pair["builds"][0], new_pair["builds"][1]]})
    return {"explanation": [alone["outcome"], alone["why"]], "reused": reused["outcome"], "whyNotReused": reused["why"],
            "stillDiffers": [differs["outcome"], differs["why"]], "older": [older["outcome"], older["why"]],
            "oneOlder": [mixed["outcome"], mixed["why"]]}
