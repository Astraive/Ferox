"""Tie files to a candidate: its build receipt, and the test receipts that may count as evidence about it."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import contents, iso_layout
from .acquire import file_digest
from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, refuse, sha256
from .lock import Lock
from .targets import Policy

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


def lineage(receipt: Mapping, lock: Lock, recipe: Mapping[str, str]) -> dict:
    """The recipe and the lock that a build came from. `recipe` is what this checkout would build with, by part.

    The receipt says both twice: as the parts of its job, and as the lock that its inputs were admitted by. A receipt whose
    parts were put together from two builds does not agree with itself, and one of another recipe not with the checkout.
    """
    build, named = receipt["build"], receipt["inputs"]["lock"]["identity"]
    found = []
    if build["job"] != sha256(canonical_bytes(dict(build["components"]))):
        found.append(Diagnostic("other-lineage", "/build/job", "is not the identity of the parts beside it", subject="job"))
    if build["components"].get("lock") != named:
        found.append(Diagnostic("other-lineage", "/build/components/lock", f"the job used {build['components'].get('lock')}, "
                                f"and the inputs were admitted by {named}", subject="lock"))
    now = {**recipe, "lock": lock.identity}
    found += [Diagnostic("other-recipe", f"/build/components/{part}", f"the build used {build['components'].get(part)}, this "
                         f"checkout has {now.get(part)}", subject=part)
              for part in sorted(now.keys() | build["components"].keys()) if now.get(part) != build["components"].get(part)]
    if found:
        raise Refusal(found)
    return {"revision": receipt["source"]["revision"], "job": build["job"], **now, "image": receipt["image"]["sha256"]}


def coverage(policy: Policy, receipt: Mapping) -> dict:
    """What the candidate says about each row of image/targets.json. An excluded row is never covered, and never missing.

    An included row needs its name among the targets, its firmware and its entry on the medium. Another row does not
    make up for one that is absent.
    """
    rows, found = {}, []
    for row in policy.rows:
        said = {"targets": row.id in receipt["targets"], "firmware": row.firmware in receipt["firmware"],
                "entry": row.firmware in iso_layout.REQUIRED
                and set(iso_layout.REQUIRED[row.firmware]) <= receipt["medium"]["transports"].keys()}
        if row.decision.status == "included":
            absent = [name for name, there in said.items() if not there]
            rows[row.id] = {"decision": "included", "status": "incomplete" if absent else "covered", "absent": absent}
            if absent:
                found.append(Diagnostic("incomplete-candidate", f"/rows/{row.id}", "the receipt does not have all of this row",
                                        subject=row.id, related=tuple(absent)))
        else:
            rows[row.id] = {"decision": row.decision.status, "status": "not claimed", "reason": row.decision.reason}
            if any(said.values()):
                found.append(Diagnostic("excluded-row", f"/rows/{row.id}", f"is claimed and out of scope: {row.decision.reason}",
                                        subject=row.id))
    found += [Diagnostic("unknown-row", "/targets", "is no row of image/targets.json", subject=name)
              for name in receipt["targets"] if name not in rows]
    if found:
        raise Refusal(found)
    return {"rows": rows, "complete": True}


def components(iso: Path, receipt: Mapping, described: Mapping) -> dict:
    """The digests inside of the ISO under the digest of the ISO itself, each read again and compared with both records."""
    files, _ = iso_layout.files(iso)
    records = {"receipt": receipt["medium"]["payload"], "contents": described["loader"]}
    root = next(name for name, place in described["media"]["files"].items() if place["role"] == "root")
    wanted = {root: {"receipt": records["receipt"].get(root), "contents": described["root"]["packing"]["digest"]}}
    for name in described["loader"]:
        if name.startswith("/"):
            wanted[name] = {source: record.get(name) for source, record in records.items()}
    parts, found = {}, []
    for name, said in wanted.items():
        parts[name] = contents.digest_of(iso, files[name]) if name in files else None
        found += [Diagnostic("stale-component", name, f"the {source} says {digest}, and the ISO has {parts[name]}", subject=name,
                             related=(source,)) for source, digest in said.items() if digest != parts[name]
                  and not (digest is None and source == "receipt" and name != root)]
    digest = file_digest(iso)
    found += [Diagnostic("other-image", f"/{source}", f"is of {named}, not of {digest}", subject=iso.name, related=(source,))
              for source, named in (("receipt", f"sha256:{receipt['image']['sha256']}"), ("contents", described["image"]["digest"]))
              if named != digest]
    if found:
        raise Refusal(found)
    return {"image": digest, "parts": parts}


@dataclass(frozen=True)
class Candidate:
    """What a test receipt has to be about to count for one image."""
    digest: str  # of the ISO, 64 hexadecimal digits
    revision: str  # the commit that it was built from
    procedures: Mapping[str, str]  # each procedure and its revision that is reviewed now
    earlier: frozenset[str] = frozenset()  # other commits that gave these very bytes


def candidate_of(receipt: Mapping, procedures: Mapping[str, str], earlier: Iterable[Mapping] = ()) -> Candidate:
    """The candidate of a build receipt. A build that no commit describes has no test receipts of its own.

    `earlier` are receipts of builds from other commits. One that made the same image from the same parts lends its commit, so
    that a commit which changed only text does not void what was seen. Any other one lends nothing.
    """
    source = receipt["source"]
    if not source.get("revision") or source.get("modified") is not False:
        raise refuse("unknown-source", "/source", "the image was not built from exactly one commit", subject="revision")
    same = frozenset(one["source"]["revision"] for one in earlier
                     if one["source"].get("modified") is False and one["image"]["sha256"] == receipt["image"]["sha256"]
                     and contents.input_tuple(one) == contents.input_tuple(receipt))
    return Candidate(receipt["image"]["sha256"], source["revision"], procedures, same)


def invalidated(candidate: Candidate, receipts: Iterable[tuple[str, Mapping]], before: Mapping, after: Mapping) -> dict:
    """Which claims of an earlier build still hold for this one, and which need a fresh result, each with what changed.

    `before` and `after` are the two build receipts. A claim is about the whole image, so any other byte of it voids the claim;
    the parts that changed are named to say why. What no change touches is kept.
    """
    old, new = before["medium"]["payload"], after["medium"]["payload"]
    parts = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
    claims = []
    for name, receipt in receipts:
        _, found = eligible(candidate, [(name, receipt)])
        claims.append({"claim": receipt.get("criterionId"), "receipt": name, "dependsOn": {
            "image": (receipt.get("subject") or {}).get("sha256"), "procedure": (receipt.get("procedure") or {}).get("id")},
            "status": "repeat" if found else "kept", "because": sorted({item.code for item in found})})
    return {"changedParts": parts, "claims": claims, "repeat": [row["claim"] for row in claims if row["status"] == "repeat"]}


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
        if (receipt.get("source") or {}).get("revision") not in (candidate.revision, *candidate.earlier):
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
