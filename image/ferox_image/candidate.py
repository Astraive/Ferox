"""Tie files to a candidate: its build receipt, and the test receipts that may count as evidence about it."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import contents
from .acquire import file_digest
from .documents import Diagnostic, Refusal, parse_json, refuse
from .lock import Lock

RECEIPT = "build-receipt.json"
CLAIMS = ("signed", "published", "supported", "released")  # what no build receipt may say of itself


def evidence(directory: Path) -> tuple[dict, dict]:
    """The receipt and the contents of a result. The ISO itself may be absent: a comparison needs only these two."""
    receipt = parse_json((directory / RECEIPT).read_bytes())
    if not isinstance(receipt, dict) or (receipt.get("kind"), receipt.get("schemaVersion")) != ("ferox-image-build", 2):
        raise refuse("unreadable-receipt", "/", f"{directory / RECEIPT} is no build receipt of version 2")
    listed = receipt["contents"]
    if file_digest(directory / listed["filename"]) != f"sha256:{listed['sha256']}":
        raise refuse("changed-file", f"/{listed['filename']}", "is not the one that the receipt names",
                     subject=listed["filename"])
    return receipt, contents.read(directory / listed["filename"])


def verify(directory: Path, lock: Lock | None) -> dict:
    """Check a result against its receipt, and the receipt against the reviewed input lock."""
    receipt, described = evidence(directory)
    found = []
    image = receipt["image"]
    for row in (image, receipt["packageLock"]):
        file = directory / row["filename"]
        if not file.is_file():
            found.append(Diagnostic("missing-file", f"/{file.name}", "is not there", subject=file.name))
        elif "sizeBytes" in row and file.stat().st_size != row["sizeBytes"]:
            found.append(Diagnostic("incomplete-file", f"/{file.name}", f"has {file.stat().st_size} bytes, not "
                                    f"{row['sizeBytes']}", subject=file.name))
        elif file_digest(file) != f"sha256:{row['sha256']}":
            found.append(Diagnostic("changed-file", f"/{file.name}", "is not the one that the receipt names",
                                    subject=file.name))
    if described["image"]["digest"] != f"sha256:{image['sha256']}":
        found.append(Diagnostic("other-contents", "/contents", "describe another image", subject=image["filename"]))
    if lock is not None and receipt["inputs"]["lock"]["identity"] != lock.identity:
        found.append(Diagnostic("other-lock", "/inputs/lock", f"the receipt names {receipt['inputs']['lock']['identity']}, "
                                f"the reviewed lock is {lock.identity}", subject="inputs.lock.json"))
    found += [Diagnostic("false-claim", f"/{claim}", "a build receipt cannot say this", subject=claim)
              for claim in CLAIMS if claim in receipt]
    if found:
        raise Refusal(found)
    return receipt


@dataclass(frozen=True)
class Candidate:
    """What a test receipt has to be about to count for one image."""
    digest: str  # of the ISO, 64 hexadecimal digits
    revision: str  # the commit that it was built from
    procedures: Mapping[str, str]  # each procedure and its revision that is reviewed now


def candidate_of(receipt: Mapping, procedures: Mapping[str, str]) -> Candidate:
    """The candidate of a build receipt. A build that no commit describes has no test receipts of its own."""
    source = receipt["source"]
    if not source.get("revision") or source.get("modified") is not False:
        raise refuse("unknown-source", "/source", "the image was not built from exactly one commit", subject="revision")
    return Candidate(receipt["image"]["sha256"], source["revision"], procedures)


def eligible(candidate: Candidate, receipts: Iterable[tuple[str, Mapping]]) -> tuple[list[str], list[Diagnostic]]:
    """Sort test receipts, given with a name each: those that may be reviewed, and why the others may not.

    Names and descriptions decide nothing. Eligible is not accepted: that is the reviewer's decision.
    """
    good, found = [], []
    for name, receipt in receipts:
        def add(code: str, path: str, message: str, name=name):
            found.append(Diagnostic(code, path, message, subject=name))

        before = len(found)
        subject, target = receipt.get("subject") or {}, receipt.get("target") or {}
        procedure, observation = receipt.get("procedure") or {}, receipt.get("observation") or {}
        if subject.get("sha256") != candidate.digest:
            add("other-image", "/subject/sha256", f"is about {subject.get('sha256')}, not {candidate.digest}")
        elif subject.get("kind") != "image":
            add("not-an-image", "/subject/kind", f"is about a {subject.get('kind')}, not a Ferox image")
        if (receipt.get("source") or {}).get("revision") != candidate.revision:
            add("other-revision", "/source/revision", "was made from another commit")
        for field in ("id", "modality", "configuration"):
            if not target.get(field):
                add("incomplete-target", f"/target/{field}", "does not say where it was seen")
        known = candidate.procedures.get(procedure.get("id"))
        if known is None:
            add("unknown-procedure", "/procedure/id", f"{procedure.get('id')} is no reviewed procedure")
        elif procedure.get("revision") != known:
            add("other-procedure", "/procedure/revision", "the procedure has changed since; repeat the test")
        if not observation.get("limitations"):
            add("missing-scope", "/observation/limitations", "does not say what it does not show")
        if len(found) == before:
            good.append(name)
    return good, found


def check_running(candidate: Mapping[str, str], running: Mapping[str, str]) -> list[Diagnostic]:
    """Whether a running live system is this candidate: its kernel package, its image and its packed root, and no name or release text."""
    return [Diagnostic("other-candidate", f"/{part}", f"is {running.get(part)!r} in the running system, and {candidate[part]!r} in the "
                       "candidate", subject=part)
            for part in ("kernel", "image", "root") if running.get(part) != candidate[part]]
