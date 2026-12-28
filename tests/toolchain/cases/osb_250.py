"""OSB-250: the directory in which an image is built leaves no trace in it."""
import evidence
from ferox_image import contents
from two_jobs import INPUTS, LIMIT, Job, compared, save, write

ticket = evidence.Ticket("OSB-250", "Absolute-path reproducibility test", limits=(
    LIMIT, "Files of packages are not searched: they come as they are. Neither is what is compressed, apart from the comparison of all bytes."))


@ticket.reference("Build the same inputs in two directories whose paths have other lengths and names.",
                  expected="Compare final output digests and preserve both jobs' receipts.",
                  require={"verdict": "reproduced", "sameBytes": True, "independent": "eligible"}, inputs=INPUTS)
def two_directories(work):
    jobs = Job(work, "a"), Job(work, "another/place with blanks/for the second job")
    for number, job in enumerate(jobs, 1):
        save(work, f"receipt-{number}.json", job.build())
    (work / "another").joinpath("place with blanks").rmdir()
    (work / "another").rmdir()
    report = compared(*jobs)
    return {"verdict": report["verdict"], "sameBytes": report["identicalBytes"], "independent": report["pair"]["status"],
            "images": [build["image"] for build in report["builds"]]}


@ticket.contrasting("Let a hook of the build write the path of its job into one file.",
                    expected="Identify the leaked path class without exposing host details.",
                    require={"found": [["leaked-path", "/usr/lib/built-in", ["work directory"]]] * 2, "pathShown": False,
                             "verdict": "nondeterministic", "first": {"path": "usr/lib/built-in", "change": "changed", "fields": ["digest"],
                                                                      "stage": "the fixture's hook"}}, inputs=INPUTS)
def path_in_a_file(work):
    jobs, found = (Job(work, "one"), Job(work, "two")), []
    for job in jobs:
        def hook(root, job=job):
            write(root, "usr/lib/built-in", f"made in {job.directory}/root\n".encode())
            ledger = {path: job.origin(path) for path in ("usr/lib/built-in", "etc/hostname")}
            found.extend(contents.leaked_paths(contents.written_here(ledger, root),
                                               {"work directory": f"{work}/", "build root": "/srv/ferox/"}))
        job.build(change_root=hook)
    report = compared(*jobs)
    return {"found": [[item.code, item.path, list(item.related)] for item in found],
            "pathShown": any(str(work) in str(item) for item in found), "verdict": report["verdict"], "first": report["root"]["first"]}
