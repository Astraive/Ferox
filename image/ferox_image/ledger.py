"""The redistribution ledger: where each locked input is used, and which evidence there is for passing it on.

It joins the lock, the package files and review records. It never decides that something may be distributed: a
component is eligible only when a reviewer's record says so for exactly these bytes and everything the record needs is
there. Anything else is pending or excluded, with the reasons. A ledger is not a release approval.
"""
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
import stat

from .acquire import everything_below, file_digest
from .archives import information, inventory
from .documents import Diagnostic, Refusal, parse_json, refuse, sha256
from .lock import RELATIVE_PATH, Fields, Lock, Package

KIND = "ferox-redistribution-reviews"
DECISIONS = ("approved", "conditional", "reference-only", "excluded")
# Firmware for devices, and what a package puts beside the kernel at boot, such as the processor microcode. Each file
# needs a decision of its own, apart from its package's. Boot loaders and the kernel are reviewed as packages.
EMBEDDED = ("boot/", "usr/lib/firmware/")


@dataclass(frozen=True)
class Source:
    """The upstream archive that a component or a resource was made from."""
    locator: str | None
    digest: str | None


@dataclass(frozen=True)
class Notice:
    path: str
    digest: str


@dataclass(frozen=True)
class Resource:
    path: str
    digest: str
    decision: str
    source: Source


@dataclass(frozen=True)
class Review:
    id: str
    component: str  # the key of a package in the lock
    digest: str  # of the package file that was reviewed
    decision: str
    reviewer: str
    source: Source
    notices: tuple[Notice, ...]
    embedded: tuple[Resource, ...]


def decode_reviews(data: bytes) -> dict[str, Review]:
    """Read the review records by their id. An absent source is kept as such, so that the ledger can point at it."""
    value = parse_json(data)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion reviews", "note")
    if not found and (value["kind"], value["schemaVersion"]) != (KIND, 1):
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r} with schema version 1")
    reviews: dict[str, Review] = {}
    for number, item in enumerate(top.items("reviews")):
        path = ("reviews", number)
        fields = Fields(found, item, path, "id component digest decision reviewer notices", "source embedded")
        review = Review(
            fields.text("id"), fields.text("component"), fields.digest("digest", "package"),
            fields.text("decision", choices=DECISIONS), fields.text("reviewer"), read_source(found, fields),
            tuple(Notice(notice.text("path", RELATIVE_PATH), notice.digest("digest", "artifact"))
                  for notice in (Fields(found, entry, (*path, "notices", place), "path digest")
                                 for place, entry in enumerate(fields.items("notices")))),
            tuple(Resource(resource.text("path", RELATIVE_PATH), resource.digest("digest", "artifact"),
                           resource.text("decision", choices=("unreviewed", *DECISIONS)), read_source(found, resource))
                  for resource in (Fields(found, entry, (*path, "embedded", place), "path digest decision", "source")
                                   for place, entry in enumerate(fields.items("embedded")))))
        if review.id in reviews:
            fields.wrong("duplicate-identity", "id", "another review has this id", subject=review.id)
        reviews[review.id] = review
    if found:
        raise Refusal(found)
    return reviews


def read_source(found: list[Diagnostic], fields: Fields) -> Source:
    source = Fields(found, fields.value.get("source", {}), (*fields.path, "source"), "", "locator digest")
    return Source(source.text("locator") or None, source.digest("digest", "artifact") or None)


def root_inventory(root: Path) -> dict[str, str]:
    """Every file of a finished root with its digest, and every link with its target. What cannot be read is an error."""
    if not root.is_dir():
        raise refuse("missing-root", "/", f"{root} is not a directory, so it says nothing about an image")
    found = {}
    for path in everything_below(root):
        key, mode = path.relative_to(root).as_posix(), path.lstat().st_mode
        if stat.S_ISLNK(mode):
            found[key] = f"link:{path.readlink()}"
        elif stat.S_ISREG(mode):
            found[key] = file_digest(path)
        elif not stat.S_ISDIR(mode):
            found[key] = f"special:{stat.filemode(mode)[0]}"  # a device, a pipe or a socket
    return found


def judge(package: Package, files: Mapping[str, str], staged: Mapping[str, str],
          reviews: Mapping[str, Review]) -> dict:
    """The evidence for one component that the image ships, and what is still open.

    files are the package's own. A notice may come from another package of the image, so it is looked up in staged.
    """
    review = reviews.get(package.review or "")
    resources = {path: {"path": path, "digest": digest, "decision": "unreviewed", "source": None}
                 for path, digest in files.items() if path.startswith(EMBEDDED) and not digest.startswith("link:")}
    if package.redistribution == "unreviewed":
        return {"verdict": "pending", "reasons": ["unreviewed"], "review": None, "source": None, "notices": [],
                "embedded": list(resources.values())}
    if review is None:
        return {"verdict": "pending", "reasons": ["missing-review"], "review": package.review, "source": None,
                "notices": [], "embedded": list(resources.values())}

    reasons = []
    current = (review.component, review.digest) == (package.key, package.digest)
    if not current:
        reasons.append("stale-review")
    if review.decision != package.redistribution:
        reasons.append("conflicting-decision")
    if not (review.source.locator and review.source.digest):
        reasons.append("missing-source")
    notices = []
    for notice in review.notices:
        state = ("stale" if not current else "missing" if notice.path not in staged else
                 "present" if staged[notice.path] == notice.digest else "changed")
        notices.append({"path": notice.path, "digest": notice.digest, "state": state})
        if state in ("missing", "changed"):
            reasons.append(f"{state}-notice")
    if not notices:
        reasons.append("missing-notice")
    for resource in review.embedded:
        if files.get(resource.path) != resource.digest:
            reasons.append("stale-resource")
            continue
        resources[resource.path] = {"path": resource.path, "digest": resource.digest, "decision": resource.decision,
                                    "source": vars(resource.source)}
        if resource.decision == "approved" and not (resource.source.locator and resource.source.digest):
            reasons.append("missing-resource-source")
    reasons += [f"{resource['decision']}-resource" for resource in resources.values()
                if resource["decision"] != "approved"]
    if review.decision == "conditional":
        reasons.append("open-conditions")  # there is no record yet that says conditions are met
    excluded = {"excluded", "reference-only"} & {review.decision, package.redistribution}
    return {"verdict": "excluded" if excluded else "pending" if reasons else "eligible",
            "reasons": sorted({*reasons, *excluded}), "review": review.id, "source": vars(review.source),
            "notices": notices, "embedded": list(resources.values())}


def make_ledger(lock: Lock, package_file: Callable[[Package], Path], reviews: Mapping[str, Review],
                shipped: Mapping[str, str] | None = None) -> dict:
    """List every locked input. With the inventory of a finished root, also say where each shipped file is from."""
    files = {package.digest: package_file(package) for package in lock.packages}
    inventories = {digest: inventory(path) for digest, path in files.items()}
    staged = shipped
    if staged is None:
        staged = {path: digest for package in lock.packages if package.target == "image"
                  for path, digest in inventories[package.digest].items()}
    components = []
    for artifact in lock.artifacts:
        components.append({"key": f"artifact:{artifact.role}", "use": "build-only", "version": artifact.version,
                           "digest": artifact.digest, "licenses": [], "recipe": None, "verdict": "not-distributed"})
    for package in lock.packages:
        recipe = information(files[package.digest], ".BUILDINFO").get("pkgbuild_sha256sum")
        row = {"key": package.key, "use": "image" if package.target == "image" else "build-only",
               "version": package.version, "digest": package.digest, "licenses": list(package.licenses),
               "recipe": {"base": package.base, "pkgbuild": f"sha256:{recipe[0]}" if recipe else None}}
        # A tool that only runs in the build is not part of the image, whatever its own terms are.
        judged = judge(package, inventories[package.digest], staged, reviews) if package.target == "image" else {
            "verdict": "not-distributed"}
        components.append(row | judged)
    in_image = [row for row in components if row["use"] == "image"]
    pending = sum(row["verdict"] != "eligible" for row in in_image)
    delta = None if shipped is None else compare_root(lock, inventories, components, shipped)
    return {
        "kind": "ferox-redistribution-ledger",
        "schemaVersion": 1,
        "lock": lock.identity,
        "note": "Evidence for a review. It approves no release and draws no conclusion about any license.",
        "components": components,
        "image": {"ingredients": [{"key": row["key"], "verdict": row["verdict"]} for row in in_image],
                  "verdicts": dict(sorted(Counter(row["verdict"] for row in in_image).items())),
                  "openItems": pending + len(delta["new"] if delta else ())},
        "root": delta,
    }


def compare_root(lock: Lock, inventories: Mapping[str, Mapping[str, str]], components: list[dict],
                 shipped: Mapping[str, str]) -> dict:
    """Find the component of each shipped file. What the image's packages did not put there is new and needs review."""
    verdicts = {row["key"]: row["verdict"] for row in components}
    owners: dict[str, str] = {}
    known: dict[str, str] = {}  # content that only build packages have, wherever it was copied to
    image = {digest for package in lock.packages if package.target == "image"
             for digest in inventories[package.digest].values()} | {sha256(b"")}
    for package in lock.packages:
        for path, digest in inventories[package.digest].items():
            if package.target == "image":
                owners.setdefault(path, package.key)
            elif digest not in image and not digest.startswith("link:"):
                known.setdefault(digest, package.key)
    contents = {package.key: inventories[package.digest] for package in lock.packages}
    files, new = Counter(), []
    for path, digest in sorted(shipped.items()):
        owner = owners.get(path)
        if owner and contents[owner][path] == digest:
            files[owner] += 1
        elif helper := known.get(digest):
            new.append({"path": path, "digest": digest, "reason": "build-only-file", "component": helper})
        else:
            new.append({"path": path, "digest": digest, "reason": "changed-file" if owner else "unowned-file",
                        "component": owner})
    return {"files": len(shipped),
            "dispositions": {verdict: sum(count for key, count in files.items() if verdicts[key] == verdict)
                             for verdict in sorted({verdicts[key] for key in files})},
            "components": dict(sorted(files.items())), "new": new}
