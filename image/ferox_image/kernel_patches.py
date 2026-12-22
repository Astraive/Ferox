"""Ferox's own kernel changes: an ordered, reviewed series, which may be empty.

See docs/architecture/kernel-patches.md. A patch file is never used because it exists; only an entry in a series
that passes every check here admits it, and only for the exact source tree it was reviewed against.
"""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import shutil
import subprocess

from .documents import Diagnostic, Refusal, canonical_bytes, pointer, refuse, sha256
from .kernel import Baseline, Override, bound_configuration, envelope, locked_kernel, option_values
from .lock import MISSING, NAME, RELATIVE_PATH, Fields, Lock, check_unique

KIND = "ferox-kernel-patch-series"
# What a reviewer has to know before a change is admitted, and where each patch came from.
ADMISSION = {"requirement": "the boot requirement that needs it",
             "upstream": "what upstream did with it, with a reference",
             "owner": "who maintains it in Ferox",
             "retireWhen": "the condition that removes it",
             "review": "the decision that admits it"}
PROVENANCE = {"author": "who wrote it", "source": "where this exact text comes from", "license": "its license",
              "distribution": "the decision on publishing it"}


@dataclass(frozen=True)
class Patch:
    id: str
    path: str
    digest: str
    requires: tuple[str, ...]  # ids of earlier patches
    configuration: Mapping[str, str]  # the option values it needs; empty means none
    admission: Mapping[str, str]
    provenance: Mapping[str, str]


@dataclass(frozen=True)
class Series:
    label: str  # for people; two trees can share it
    tree: str  # the tree_digest of the source that the patches were reviewed against
    review: str | None  # the decision on the series as a whole, also when it is empty
    patches: tuple[Patch, ...]

    @property
    def identity(self) -> str:
        return sha256(canonical_bytes(document(self)))


def decode_series(data: bytes | None) -> Series:
    """Read a series in its declared order. No file at all is a missing review, not an empty series."""
    if data is None:
        raise refuse("missing-series", "/", "nobody declared which changes the kernel has; an empty series says none")
    value = envelope(data, KIND)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion base patches", "review")
    base = Fields(found, value.get("base", MISSING), ("base",), "label tree")
    patches = []
    for number, item in enumerate(top.items("patches")):
        row = Fields(found, item, ("patches", number), "id path digest requires configuration",
                     "admission provenance", subject=item.get("id") if isinstance(item, dict) else None)
        patches.append(Patch(row.text("id", NAME), row.text("path", RELATIVE_PATH), row.digest("digest", "artifact"),
                             row.names("requires"), option_values(row, "configuration", "y|m|n"),
                             texts(found, row, "admission", ADMISSION), texts(found, row, "provenance", PROVENANCE)))
    series = Series(base.text("label"), base.digest("tree", "artifact"), top.optional_text("review"), tuple(patches))
    check_unique(found, "patches", [(patch.id, patch.digest) for patch in patches])
    if not found:
        check_order(found, series)
    if found:
        raise Refusal(found)
    return series


def texts(found: list[Diagnostic], row: Fields, name: str, keys: Mapping[str, str]) -> dict[str, str]:
    """Read what is there. A missing answer keeps the patch out later, where the reviewer sees every reason."""
    fields = Fields(found, row.value.get(name, {}), (*row.path, name), "", " ".join(keys), subject=row.subject)
    return {key: text for key in keys if (text := fields.optional_text(key))}


def check_order(found: list[Diagnostic], series: Series) -> None:
    position = {patch.id: number for number, patch in enumerate(series.patches)}
    for number, patch in enumerate(series.patches):
        for name in patch.requires:
            if position.get(name, number) >= number:
                found.append(Diagnostic("unsatisfied-prerequisite", pointer("patches", number, "requires"),
                                        f"{patch.id} needs {name} before it", subject=patch.id,
                                        related=(name, pointer("patches", position[name]) if name in position
                                                 else "absent")))


def document(series: Series) -> dict:
    return {"kind": KIND, "schemaVersion": 1, "base": {"label": series.label, "tree": series.tree},
            **({"review": series.review} if series.review else {}),
            "patches": [{**asdict(patch), "requires": list(patch.requires)} for patch in series.patches]}


def serialize_series(series: Series) -> bytes:
    return (json.dumps(document(series), ensure_ascii=False, indent=2) + "\n").encode("utf-8")


@dataclass(frozen=True)
class Verdict:
    """The answer for one patch: what was recorded, and what is missing."""
    id: str
    admitted: bool
    missing: tuple[str, ...]
    admission: Mapping[str, str]
    provenance: Mapping[str, str]


def assess(series: Series) -> tuple[Verdict, ...]:
    """Apply the admission rubric and the provenance ledger to each patch. One that needs a held patch is held too."""
    verdicts: dict[str, Verdict] = {}
    for patch in series.patches:
        missing = [f"/admission/{key}" for key in ADMISSION if key not in patch.admission]
        missing += [f"/provenance/{key}" for key in PROVENANCE if key not in patch.provenance]
        missing += [f"prerequisite {name}" for name in patch.requires if not verdicts[name].admitted]
        verdicts[patch.id] = Verdict(patch.id, not missing, tuple(missing), patch.admission, patch.provenance)
    return tuple(verdicts.values())


def approved_queue(series: Series) -> tuple[str, ...]:
    return tuple(verdict.id for verdict in assess(series) if verdict.admitted)


def check_review(series: Series) -> None:
    """A series is used whole or not at all: without one patch it would be another series."""
    found = [Diagnostic("patch-not-admitted", pointer("patches", number), ", ".join(verdict.missing),
                        subject=verdict.id) for number, verdict in enumerate(assess(series)) if not verdict.admitted]
    if series.review is None:
        found.append(Diagnostic("unreviewed-series", "/review", "no decision covers this series"))
    if found:
        raise Refusal(found)


def map_configuration(series: Series, options: Mapping[str, str], overrides: tuple[Override, ...] = ()) -> dict:
    """State each patch's configuration needs against the effective options, with the declared local overrides."""
    declared = {override.option: override.value for override in overrides}
    chosen: dict[str, tuple[str, str]] = {}
    found, result = [], {}
    for number, patch in enumerate(series.patches):
        needs = {}
        for option, value in patch.configuration.items():
            path = pointer("patches", number, "configuration", option)
            effective = declared.get(option, options.get(option, "n"))
            other = chosen.setdefault(option, (patch.id, value))
            if other[1] != value:
                found.append(Diagnostic("contradictory-configuration", path, f"{other[0]} needs {other[1]}, "
                                        f"{patch.id} needs {value}", subject=option, related=(other[0], patch.id)))
            elif effective != value:
                code = "contradictory-configuration" if option in declared else "undeclared-override"
                found.append(Diagnostic(code, path, f"{patch.id} needs {value}; "
                                        f"{'the override' if option in declared else 'the configuration'} has "
                                        f"{effective}", subject=option, related=(patch.id,)))
            needs[option] = {"needs": value, "configuration": options.get(option, "n"),
                             "change": options.get(option, "n") != value}
        result[patch.id] = needs or "none"
    if found:
        raise Refusal(found)
    return result


def tree_digest(directory: Path) -> str:
    """Identify a source tree by the paths, kinds and bytes of its files. Times and owners do not count."""
    rows = []
    for parent, directories, files in os.walk(directory):
        for name in (*files, *(name for name in directories if (Path(parent) / name).is_symlink())):
            path = Path(parent) / name
            if path.is_symlink():
                kind, data = "link", os.fsencode(os.readlink(path))
            else:
                kind, data = "executable" if path.stat().st_mode & 0o100 else "file", path.read_bytes()
            rows.append([path.relative_to(directory).as_posix(), kind, sha256(data)])
    return sha256(canonical_bytes(sorted(rows)))


def check_files(series: Series, directory: Path) -> dict[str, bytes]:
    """Read every patch in order and compare all digests before any of them may be used."""
    found, contents = [], {}
    for number, patch in enumerate(series.patches):
        path = directory / patch.path
        contents[patch.id] = path.read_bytes() if path.is_file() else b""
        digest = sha256(contents[patch.id]) if path.is_file() else "absent"
        if digest != patch.digest:
            found.append(Diagnostic("digest-mismatch", pointer("patches", number, "digest"),
                                    "the file is not the reviewed patch", subject=patch.id,
                                    related=(patch.digest, digest)))
    if found:
        raise Refusal(found)
    return contents


def check_base(series: Series, pristine: Path) -> str:
    digest = tree_digest(pristine)
    if digest != series.tree:
        raise refuse("rebase-review-required", "/base/tree",
                     f"this tree is not the one the series was reviewed against, whatever its version; both can say "
                     f"{series.label}", subject=series.label, related=(series.tree, digest))
    return digest


def apply_series(series: Series, patches: Path, pristine: Path, work: Path, options: Mapping[str, str],
                 overrides: tuple[Override, ...] = ()) -> str:
    """Copy the pristine tree to a new directory and apply the series there. Every check comes before the copy."""
    check_review(series)
    map_configuration(series, options, overrides)
    contents = check_files(series, patches)
    check_base(series, pristine)
    shutil.copytree(pristine, work, symlinks=True)
    for patch in series.patches:
        # GIT_CEILING_DIRECTORIES: treat the copy as plain files, also when it lies inside a repository.
        run = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=work, input=contents[patch.id],
                             env=os.environ | {"GIT_CEILING_DIRECTORIES": str(work.resolve().parent)},
                             capture_output=True, check=False)
        if run.returncode:
            shutil.rmtree(work)
            raise refuse("patch-does-not-apply", pointer("patches", series.patches.index(patch)),
                         run.stderr.decode(errors="replace").strip(), subject=patch.id)
    return tree_digest(work)


def no_change(series: Series, baseline: Baseline) -> dict:
    """The decision that the kernel is used as the distribution built it."""
    check_review(series)
    if series.patches:
        raise refuse("series-not-empty", "/patches", "these changes are not in the distribution's kernel",
                     related=tuple(patch.id for patch in series.patches))
    if series.tree != baseline.tree:
        raise refuse("rebase-review-required", "/base/tree", "the series was reviewed for another source tree",
                     subject=series.label, related=(series.tree, baseline.tree))
    return {"decision": "no-change", "kernel": baseline.identity, "package": baseline.package.digest,
            "series": series.identity, "review": series.review}


def stock_fallback(baseline: Baseline, lock: Lock, configuration: bytes, series: Series,
                   evidence: Mapping[str, str]) -> dict:
    """Decide whether the unchanged distribution kernel may stand in. It needs all of its own conditions.

    evidence maps a kernel package digest to results that were observed with it. A result of another kernel,
    a patched one included, says nothing about this one.
    """
    package = locked_kernel(baseline, lock)
    bound_configuration(baseline, configuration)
    decision = no_change(series, baseline)
    if package.digest not in evidence:
        raise refuse("missing-evidence", "/package/digest", "no result was observed with this package",
                     subject=package.key, related=tuple(sorted(evidence)))
    return {"decision": "stock-kernel-eligible", "kernel": baseline.identity,
            "conditions": {"packageInLock": package.digest, "configuration": baseline.configuration.digest,
                           "emptySeries": decision["series"], "evidence": evidence[package.digest]}}
