"""OSB-041: an offline run names everything it lacks, and who needs it."""
import shutil

import evidence
from lab import FIXTURE, Lab, identities, reasons

ticket = evidence.Ticket(
    "OSB-041", "Offline completeness report",
    limits=("No mirror is configured, so the program has no address to open. check-image-inputs.yml also runs it "
            "without any network interface.",))


def preload(lab, *omitted: str):
    """All files of the archive in one flat directory, like pacman's cache."""
    directory = lab.stores / "preload"
    directory.mkdir()
    for file in (lab.root / "repos/2026/01/02", lab.root / "iso"):
        for path in file.rglob("*"):
            if path.is_file() and path.name not in omitted:
                shutil.copy(path, directory)
    return directory


@ticket.reference("Read a complete preload directory without a network route.",
                  expected="The exact required set, with where each object was found.",
                  require={"state": "complete", "exactSet": True, "sources": ["preload"]}, inputs=(FIXTURE,))
def complete_directory(work):
    with Lab(work) as lab:
        directory = preload(lab)
        report = lab.acquire("complete.json", preload=(directory,), preload_directory=directory)
        sources = {attempt["source"] for item in report["observations"] for attempt in item["attempts"]}
        required = [item.digest for item in (*lab.lock.snapshot.indexes, *lab.lock.artifacts, *lab.lock.packages)]
        return {"state": report["state"], "found": identities(report),
                "sources": sorted(source.replace("preload_directory", "preload") for source in sources),
                "exactSet": {digest for digest in identities(report).values() if digest} == set(required)}


@ticket.contrasting("Omit a package and a shared prerequisite.",
                    expected="Both misses and every affected consumer, in a stable order.",
                    require={"unresolved": [
                        {"code": "unavailable-object", "path": "/packages/1", "subject": "build:core/leaf",
                         "related": ["build:extra/tool", "image:core/app", "image:core/leaf", "image:core/view-basic"]},
                        {"code": "unavailable-object", "path": "/packages/6", "subject": "image:extra/radio-firmware",
                         "related": []}], "sameTwice": True}, inputs=(FIXTURE,))
def two_omissions(work):
    with Lab(work) as lab:
        directory = preload(lab, "leaf-1-1-x86_64.pkg.tar", "radio-firmware-3-1-any.pkg.tar")
        reports = [lab.acquire(f"run-{number}.json", preload=(directory,), store=f"store-{number}",
                               preload_directory=directory) for number in (1, 2)]
        return {"unresolved": reasons(reports[0]), "sameTwice": reports[0] == reports[1],
                "messages": [item["message"] for item in reports[0]["unresolved"]]}
