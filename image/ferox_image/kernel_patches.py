"""Ferox's own kernel changes: an ordered, reviewed series, which may be empty.

See docs/architecture/kernel-patches.md. A patch file is never used because it exists; only an entry in a series
that passes every check here admits it, and only for the exact source tree it was reviewed against.
"""
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
import json
import os
import re
import shutil
import subprocess

from .acquire import everything_below
from .documents import Diagnostic, Refusal, canonical_bytes, pointer, refuse, sha256
from .kernel import Baseline, Override, bound_configuration, envelope, locked_kernel, option_values, read_options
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
    requires: tuple[str, ...]  # ids of earlier or retired patches
    paths: tuple[str, ...]  # the source files it was approved to change
    before: str  # the tree_digest it was reviewed against, and the one it leaves
    after: str
    configuration: Mapping[str, str]  # the option values it needs; empty means none
    admission: Mapping[str, str]
    provenance: Mapping[str, str]


@dataclass(frozen=True)
class Retired:
    """A patch that the base replaced. What requires it keeps saying so; without the evidence it stays blocked."""
    id: str
    digest: str
    tree: str | None  # the base in which an equivalent change was found
    upstream: str | None  # that change, with a reference
    review: str | None  # the decision that they are equivalent


@dataclass(frozen=True)
class Series:
    label: str  # for people; two trees can share it
    tree: str  # the tree_digest of the source that the patches were reviewed against
    review: str | None  # the decision on the series as a whole, also when it is empty
    patches: tuple[Patch, ...]
    retired: tuple[Retired, ...] = ()

    @property
    def identity(self) -> str:
        return sha256(canonical_bytes(document(self)))


def decode_series(data: bytes | None) -> Series:
    """Read a series in its declared order. No file at all is a missing review, not an empty series."""
    if data is None:
        raise refuse("missing-series", "/", "nobody declared which changes the kernel has; an empty series says none")
    value = envelope(data, KIND)
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion base patches", "review retired")
    base = Fields(found, value.get("base", MISSING), ("base",), "label tree")
    patches = []
    for number, item in enumerate(top.items("patches")):
        row = Fields(found, item, ("patches", number), "id path digest requires paths before after configuration",
                     "admission provenance", subject=item.get("id") if isinstance(item, dict) else None)
        patches.append(Patch(row.text("id", NAME), row.text("path", RELATIVE_PATH), row.digest("digest", "artifact"),
                             row.names("requires"), row.strings("paths", RELATIVE_PATH),
                             row.digest("before", "artifact"), row.digest("after", "artifact"),
                             option_values(row, "configuration", "y|m|n"),
                             texts(found, row, "admission", ADMISSION), texts(found, row, "provenance", PROVENANCE)))
    retired = []
    for number, item in enumerate(top.items("retired") if "retired" in value else ()):
        row = Fields(found, item, ("retired", number), "id digest", "tree upstream review",
                     subject=item.get("id") if isinstance(item, dict) else None)
        retired.append(Retired(row.text("id", NAME), row.digest("digest", "artifact"),
                               row.digest("tree", "artifact") if "tree" in row.value else None,
                               row.optional_text("upstream"), row.optional_text("review")))
    series = Series(base.text("label"), base.digest("tree", "artifact"), top.optional_text("review"), tuple(patches),
                    tuple(retired))
    check_unique(found, "patches", [(patch.id, patch.digest) for patch in patches])
    check_unique(found, "retired", [(patch.id, patch.digest) for patch in retired])
    found += [Diagnostic("duplicate-identity", pointer("retired", number), "the series still has this patch",
                         subject=one.id, related=(pointer("patches", other),))
              for number, one in enumerate(retired) for other, patch in enumerate(patches) if one.id == patch.id != ""]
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
    retired = {patch.id for patch in series.retired}
    for number, patch in enumerate(series.patches):
        for name in patch.requires:
            if name not in retired and position.get(name, number) >= number:
                found.append(Diagnostic("unsatisfied-prerequisite", pointer("patches", number, "requires"),
                                        f"{patch.id} needs {name} before it", subject=patch.id,
                                        related=(name, pointer("patches", position[name]) if name in position
                                                 else "absent")))


def document(series: Series) -> dict:
    return {"kind": KIND, "schemaVersion": 1, "base": {"label": series.label, "tree": series.tree},
            **({"review": series.review} if series.review else {}),
            "patches": [{**asdict(patch), "requires": list(patch.requires), "paths": list(patch.paths)}
                        for patch in series.patches],
            **({"retired": [{key: value for key, value in asdict(patch).items() if value is not None}
                            for patch in series.retired]} if series.retired else {})}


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


def dependencies(series: Series) -> dict[str, dict[str, dict]]:
    """Say for each patch why each one it requires is there: earlier in the series, or in the base instead of it."""
    retired = {patch.id: patch for patch in series.retired}
    position = {patch.id: number for number, patch in enumerate(series.patches)}
    result: dict[str, dict[str, dict]] = {}
    for patch in series.patches:
        result[patch.id] = {}
        for name in patch.requires:
            if name in retired:
                one = retired[name]
                proven = bool(one.upstream and one.review and one.tree == series.tree)
                result[patch.id][name] = {"from": "base" if proven else "nowhere", "tree": one.tree,
                                          "upstream": one.upstream, "review": one.review}
            else:
                result[patch.id][name] = {"from": "series", "position": position[name]}
    return result


def assess(series: Series) -> tuple[Verdict, ...]:
    """Apply the admission rubric and the provenance ledger to each patch. One that needs a held patch is held too."""
    verdicts: dict[str, Verdict] = {}
    needs = dependencies(series)
    for patch in series.patches:
        missing = [f"/admission/{key}" for key in ADMISSION if key not in patch.admission]
        missing += [f"/provenance/{key}" for key in PROVENANCE if key not in patch.provenance]
        missing += [f"prerequisite {name}" for name, need in needs[patch.id].items()
                    if need["from"] == "nowhere" or need["from"] == "series" and not verdicts[name].admitted]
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


def tree_files(directory: Path) -> dict[str, tuple[str, str]]:
    """The kind and the digest of every file and link in a source tree. One that cannot be read is an error."""
    files = {}
    for path in everything_below(directory):
        if path.is_symlink():
            kind, data = "link", os.fsencode(os.readlink(path))
        elif path.is_dir():
            continue
        else:
            kind, data = "executable" if path.stat().st_mode & 0o100 else "file", path.read_bytes()
        files[path.relative_to(directory).as_posix()] = (kind, sha256(data))
    return files


def files_digest(files: Mapping[str, tuple[str, str]]) -> str:
    return sha256(canonical_bytes(sorted([name, *row] for name, row in files.items())))


def tree_digest(directory: Path) -> str:
    """Identify a source tree by the paths, kinds and bytes of its files. Times and owners do not count."""
    return files_digest(tree_files(directory))


def changes(before: Mapping[str, tuple[str, str]], after: Mapping[str, tuple[str, str]]) -> dict[str, dict]:
    """What each side has at every path that differs, as "kind digest"."""
    return {name: {side: " ".join(files[name]) if name in files else "absent"
                   for side, files in (("before", before), ("after", after))}
            for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)}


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


def check_chain(series: Series) -> None:
    """Each patch must have been reviewed on the tree that the one before it leaves."""
    found, expected = [], series.tree
    for number, patch in enumerate(series.patches):
        if patch.before != expected:
            found.append(Diagnostic("mixed-series", pointer("patches", number, "before"),
                                    "this patch was reviewed on another tree than the one it would get",
                                    subject=patch.id, related=(expected, patch.before)))
        expected = patch.after
    if found:
        raise Refusal(found)


def check_base(series: Series, pristine: Path) -> str:
    digest = tree_digest(pristine)
    if digest == series.tree:
        return digest
    if applied := [patch.id for patch in series.patches if patch.after == digest]:
        raise refuse("already-applied", "/base/tree", f"this tree already has the series up to {applied[-1]}; start "
                     "from the pristine one", subject=applied[-1], related=(series.tree, digest))
    raise refuse("rebase-review-required", "/base/tree",
                 f"this tree is not the one the series was reviewed against, whatever its version; both can say "
                 f"{series.label}", subject=series.label, related=(series.tree, digest))


@dataclass(frozen=True)
class Step:
    """What one patch did."""
    id: str
    digest: str
    before: str
    after: str
    files: Mapping[str, Mapping[str, str]]  # see changes()


@dataclass(frozen=True)
class Replay:
    """The journal of one application of a series, and the files that it left."""
    series: str
    base: str
    steps: tuple[Step, ...]
    files: Mapping[str, tuple[str, str]] = field(repr=False)

    @property
    def tree(self) -> str:
        return self.steps[-1].after if self.steps else self.base

    def journal(self) -> dict:
        return {"series": self.series, "base": self.base, "steps": [asdict(step) for step in self.steps],
                "tree": self.tree}


def git_apply(directory: Path, patch: bytes, *options: str) -> tuple[str, str]:
    """Run git apply; return "exact", "moved" or "refused", and its messages.

    git takes a hunk at another line than the patch names and only mentions it, which is "moved" here.
    """
    # The ceiling makes git treat the directory as plain files, also when it lies inside a repository. No personal
    # settings: apply.ignoreWhitespace would loosen the comparison.
    run = subprocess.run(["git", "apply", "--verbose", "--whitespace=nowarn", *options, "-"], cwd=directory,
                         input=patch, capture_output=True, check=False,
                         env=os.environ | {"GIT_CEILING_DIRECTORIES": str(directory.resolve().parent), "LC_ALL": "C",
                                           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    text = run.stderr.decode(errors="replace").strip()
    moved = re.search(r"^Hunk #\d+ succeeded at \d+ \(offset ", text, re.MULTILINE)
    return "refused" if run.returncode else "moved" if moved else "exact", text


def apply_patch(series: Series, number: int, content: bytes, work: Path, files: dict) -> dict:
    """Apply one patch to the work tree. It must fit exactly, change the approved files and leave the reviewed tree."""
    patch = series.patches[number]
    result, text = git_apply(work, content)
    if result == "refused":
        raise refuse("patch-does-not-apply", pointer("patches", number), text, subject=patch.id)
    if result == "moved":
        raise refuse("context-drift", pointer("patches", number), f"the source moved, so somebody has to look at the "
                     f"patch again: {text}", subject=patch.id)
    after = tree_files(work)
    delta = changes(files, after)
    found = [Diagnostic("unreviewed-path", pointer("patches", number, "paths"), f"{patch.id} changes {name}, which is "
                        "outside its approved files", subject=patch.id, related=(name,))
             for name in delta if name not in patch.paths]
    found += [Diagnostic("unchanged-path", pointer("patches", number, "paths"), f"{patch.id} was approved to change "
                         f"{name} and does not", subject=patch.id, related=(name,))
              for name in patch.paths if name not in delta]
    if not found and (digest := files_digest(after)) != patch.after:
        found.append(Diagnostic("unreviewed-result", pointer("patches", number, "after"), "the patch leaves another "
                                "tree than the reviewed one", subject=patch.id, related=(patch.after, digest)))
    if found:
        raise Refusal(found)
    return after


def partial_tree(work: Path) -> Path:
    """The name of a work tree until it is whole. Neither it nor the whole one may be there already."""
    partial = work.with_name(work.name + ".partial")
    for path, code in ((work, "existing-work-tree"), (partial, "interrupted-work-tree")):
        if os.path.lexists(path):
            raise refuse(code, "/", f"{path} is there; remove it, and start again from the pristine tree")
    return partial


def apply_series(series: Series, patches: Path, pristine: Path, work: Path, options: Mapping[str, str],
                 overrides: tuple[Override, ...] = ()) -> Replay:
    """Copy the pristine tree to a new directory and apply the series there. Every check comes before the copy.

    The copy has another name until the last patch is in, so a tree called `work` is always whole. A refusal removes
    the copy. An interruption leaves it, and it is never used again.
    """
    check_review(series)
    map_configuration(series, options, overrides)
    check_chain(series)
    contents = check_files(series, patches)
    partial = partial_tree(work)
    check_base(series, pristine)
    shutil.copytree(pristine, partial, symlinks=True)
    try:
        files, steps = tree_files(partial), []
        if files_digest(files) != series.tree:
            raise refuse("source-drift", "/base/tree", "the copy is not the pristine tree", subject=series.label)
        for number, patch in enumerate(series.patches):
            after = apply_patch(series, number, contents[patch.id], partial, files)
            steps.append(Step(patch.id, patch.digest, patch.before, patch.after, changes(files, after)))
            files = after
    except Refusal:
        shutil.rmtree(partial)
        raise
    partial.rename(work)
    return Replay(series.identity, series.tree, tuple(steps), files)


def check_staged(replay: Replay, work: Path) -> str:
    """The work tree must still be what the replay left. Name every file that is not, also for an empty series."""
    delta = changes(replay.files, tree_files(work))
    if delta:
        raise Refusal([Diagnostic("source-drift", pointer(name), "no patch in the series made this change",
                                  subject=name, related=(row["before"], row["after"])) for name, row in delta.items()])
    return replay.tree


def resolve_configuration(series: Series, configuration: bytes, overrides: tuple[Override, ...], source: Path,
                          output: Path) -> dict:
    """Let the patched tree's own Kconfig settle the options, in a new directory outside the tree.

    Kconfig drops an option whose dependencies are not met and says nothing. Every option that a patch or an override
    asks for has to come back with its value, or nothing may be compiled.
    """
    options = read_options(configuration)
    map_configuration(series, options, overrides)
    wanted = [(override.option, override.value, pointer("overrides", number), "override")
              for number, override in enumerate(overrides)]
    wanted += [(option, value, pointer("patches", number, "configuration", option), patch.id)
               for number, patch in enumerate(series.patches) for option, value in patch.configuration.items()]
    requested = options | {override.option: override.value for override in overrides}
    data = "".join(f"# {name} is not set\n" if value == "n" else f"{name}={value}\n"
                   for name, value in requested.items()).encode()
    output.mkdir()
    (output / ".config").write_bytes(data)
    run = subprocess.run(["make", "--silent", "-C", str(source), f"O={output.resolve()}", "olddefconfig"],
                         capture_output=True, check=False)
    if run.returncode:
        raise refuse("unresolved-configuration", "/", run.stderr.decode(errors="replace").strip())
    result = (output / ".config").read_bytes()
    effective = read_options(result)
    found = [Diagnostic("unresolved-option", path, f"{name} needs {value}; Kconfig leaves {effective.get(option, 'n')}",
                        subject=option, related=(name, value, effective.get(option, "n")))
             for option, value, path, name in wanted if effective.get(option, "n") != value]
    if found:
        raise Refusal(found)
    report: dict[str, dict] = {}
    for option, value, _, name in wanted:
        report.setdefault(option, {"configuration": options.get(option, "n"), "effective": value,
                                   "neededBy": []})["neededBy"].append(name)
    return {"requested": sha256(data), "effective": sha256(result), "options": report,
            "settledByKconfig": {name: [requested.get(name, "n"), effective.get(name, "n")]
                                 for name in sorted(requested.keys() | effective.keys())
                                 if requested.get(name, "n") != effective.get(name, "n")}}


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
