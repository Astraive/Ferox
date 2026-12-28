"""OSB-255: other inputs explain another output. Only equal inputs with another output show a build that does not repeat."""
import evidence
from two_jobs import INPUTS, LIMIT, Job, compared, write

ticket = evidence.Ticket("OSB-255", "Input equivalence check", limits=(
    LIMIT, "The other revision of the packer is another version in the receipt; its output is made by hand."))


def shown(report):
    return {"verdict": report["verdict"], "inputs": len({build["inputs"] for build in report["builds"]}),
            "images": len({build["image"] for build in report["builds"]}), "firstLayer": report["firstLayer"]}


@ticket.reference("Build the same inputs in two jobs, once with equal output, and once with a file that differs without a reason.",
                  expected="Return a reproducibility verdict tied to both identities.",
                  require={"equal": {"verdict": "reproduced", "inputs": 1, "images": 1, "firstLayer": None},
                           "unequal": {"verdict": "nondeterministic", "inputs": 1, "images": 2, "firstLayer": "root-entry"}}, inputs=INPUTS)
def same_inputs(work):
    jobs = [Job(work, name) for name in ("one", "two", "three")]
    for number, job in enumerate(jobs):
        job.build(change_root=lambda root, number=number: write(root, "usr/lib/order", b"b a" if number == 2 else b"a b"))
    equal, unequal = compared(*jobs[:2]), compared(jobs[0], jobs[2])
    return {"equal": shown(equal), "unequal": shown(unequal), "builds": equal["builds"]}


@ticket.contrasting("Let the second job have another revision of the packer, once with another output and once with the same.",
                    expected="Report different inputs instead of unexplained nondeterminism.",
                    require={"otherOutput": {"verdict": "different-inputs", "inputs": 2, "images": 2, "firstLayer": "input-set"},
                             "sameOutput": {"verdict": "different-inputs", "inputs": 2, "images": 1, "firstLayer": "input-set"},
                             "named": [{"path": "tools", "tool": ["mksquashfs"]}]}, inputs=INPUTS)
def other_helper(work):
    first = Job(work, "one")
    first.build(change_root=lambda root: write(root, "usr/lib/order", b"a b"))
    reports = []
    for name, data in (("other", b"b a"), ("same", b"a b")):
        job = Job(work, name, tools={"mksquashfs": "squashfs-tools of another revision"})
        job.build(change_root=lambda root, data=data: write(root, "usr/lib/order", data))
        reports.append(compared(first, job))
    return {"otherOutput": shown(reports[0]), "sameOutput": shown(reports[1]), "named": [
        {"path": row["path"], "tool": [name for name in row["values"][0] if row["values"][0][name] != row["values"][1][name]]}
        for row in reports[0]["layers"]["input-set"]]}
