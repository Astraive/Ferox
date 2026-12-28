"""The kernel patch queue: OSB-085 to OSB-090 and OSB-098 to OSB-101, on a made-up source tree."""
from dataclasses import asdict, replace
from pathlib import Path
import os
import shutil
import subprocess
import sys

import evidence
from ferox_image.documents import canonical_bytes, parse_json, sha256
from ferox_image.kernel import Override, read_options
from ferox_image.kernel_patches import (approved_queue, apply_series, assess, check_staged, decode_series,
                                        dependencies, resolve_configuration, serialize_series, tree_digest, tree_files)
from ferox_image.kernel_rebase import compare_upstream, rebase

MADE_UP = "The source tree, the patches and the decisions are made up. Ferox has no kernel patch."
SOURCE, PATCHES = "tests/evidence/fixtures/kernel-source", "tests/evidence/fixtures/kernel-patches"
INPUTS = (SOURCE, PATCHES)
OVERRIDES = (Override("CONFIG_EXAMPLE_EARLY", "y", "example-early", None),)
DRIVER, OPTIONS, GREETING = "drivers/example/example.c", "drivers/example/Kconfig", "init/greeting.c"

# What a person expects in the files, written by hand and not taken from the program.
DRIVER_BEFORE = """/* A made-up driver. It is never compiled. */
#define EXAMPLE_TIMEOUT 5

int example_start(void)
{
	return EXAMPLE_TIMEOUT;
}
"""
DRIVER_AFTER = DRIVER_BEFORE.replace("TIMEOUT 5", "TIMEOUT 30")
GREETING_BEFORE = '/* A made-up file. It is never compiled. */\nconst char greeting[] = "example kernel\\n";\n'
GREETING_AFTER = GREETING_BEFORE.replace('"example', '"changed example')
OPTIONS_BEFORE = """config EXAMPLE
	bool "Example device"
	default y
	help
	  A made-up device for the tests of the patch series.
"""
OPTIONS_AFTER = OPTIONS_BEFORE + """
config EXAMPLE_EARLY
	bool "Start the example device early"
	depends on EXAMPLE
"""


def expected(text: str) -> str:
    return "file " + sha256(text.encode())


def reviewed(work: Path, name: str, edit=lambda value: None, tree: str = "kernel-source"):
    """Write a series as its author would: patch(1), not the program under test, makes the reviewed trees."""
    value = parse_json((work / "kernel-patches/series.json").read_bytes())
    edit(value)
    scratch = work / "author"
    shutil.copytree(work / tree, scratch)
    value["base"]["tree"] = tree_digest(scratch)
    for patch in value["patches"]:
        file = work / "kernel-patches" / patch["path"]
        patch |= {"digest": sha256(file.read_bytes()), "before": tree_digest(scratch)}
        subprocess.run(["patch", "--silent", "--strip=1", "--no-backup-if-mismatch", "--directory", scratch, "--input",
                        file], check=True)
        patch["after"] = tree_digest(scratch)
    shutil.rmtree(scratch)
    (work / name).write_text(evidence.spell(value), encoding="utf-8")
    return decode_series((work / name).read_bytes())


def series_of(work: Path):
    return decode_series((work / "kernel-patches/series.json").read_bytes())


def stage(work: Path, series, tree: str = "kernel-source", target: str = "work"):
    options = read_options((work / "kernel-patches/example.config").read_bytes())
    needed = {option for patch in series.patches for option in patch.configuration}
    return apply_series(series, work / "kernel-patches", work / tree, work / target, options,
                        tuple(item for item in OVERRIDES if item.option in needed))


def left(work: Path, target: str = "work") -> dict:
    """What a refusal left behind."""
    return {"workTree": (work / target).exists(), "partialTree": (work / f"{target}.partial").exists(),
            "pristineUnchanged": tree_digest(work / "kernel-source") == series_of(work).tree}


NOTHING = {"workTree": False, "partialTree": False, "pristineUnchanged": True}


def codes(refused: list[dict]) -> list[list[str]]:
    return [[item["code"], item["path"], item["subject"]] for item in refused]


def keep(*names):
    def edit(value):
        value["patches"] = [patch for patch in value["patches"] if patch["id"] in names]
    return edit


# --- OSB-085 ----------------------------------------------------------------------

journal = evidence.Ticket("OSB-085", "Per-edit replay journal", limits=(MADE_UP,))


@journal.reference("Apply two independent text edits in sequence.",
                   expected="Record pre-image and post-image digests for each step.",
                   require={"steps": ["example-timeout", "greeting-text"], "chained": True,
                            "files": [{DRIVER: {"before": expected(DRIVER_BEFORE), "after": expected(DRIVER_AFTER)}},
                                      {GREETING: {"before": expected(GREETING_BEFORE),
                                                  "after": expected(GREETING_AFTER)}}],
                            "pristineUnchanged": True}, inputs=INPUTS)
def two_edits(work):
    series = reviewed(work, "two.json", keep("example-timeout", "greeting-text"))
    replay = stage(work, series)
    trees = [replay.base, *(step.after for step in replay.steps)]
    return {"steps": [step.id for step in replay.steps], "files": [step.files for step in replay.steps],
            "chained": [step.before for step in replay.steps] == trees[:-1] and tree_digest(work / "work") == trees[-1],
            "journal": replay.journal(), **left(work)}


@journal.contrasting("Make the second change inapplicable.",
                     expected="Discard the partial result and preserve the pristine source.",
                     require={"refused": [["patch-does-not-apply", "/patches/1", "greeting-text"]], **NOTHING},
                     inputs=INPUTS)
def inapplicable_second(work):
    series = reviewed(work, "two.json", keep("example-timeout", "greeting-text"))
    file = work / "kernel-patches/greeting-text.patch"
    file.write_text(file.read_text().replace('-const char greeting[] = "example', '-const char greeting[] = "other'))
    first, second = series.patches
    series = replace(series, patches=(first, replace(second, digest=sha256(file.read_bytes()))))
    return {"refused": codes(evidence.refusals(lambda: stage(work, series))), **left(work)}


# --- OSB-086 ----------------------------------------------------------------------

second = evidence.Ticket("OSB-086", "Second-application trace", limits=(MADE_UP,))


@second.reference("Replay the series from a fresh verified base.",
                  expected="The post-image matches the reviewed output.",
                  require={"matches": True, "greeting": GREETING_AFTER}, inputs=INPUTS)
def fresh_base(work):
    series = reviewed(work, "reviewed.json")
    replay = stage(work, series)
    return {"reviewed": series.patches[-1].after, "result": replay.tree,
            "matches": tree_digest(work / "work") == series.patches[-1].after,
            "greeting": (work / "work" / GREETING).read_text()}


@second.contrasting("Start from the already modified tree, whole and after its first patch.",
                    expected="Reject duplicate application before producing another derivative.",
                    require={"whole": [["already-applied", "/base/tree", "greeting-text"]],
                             "afterFirst": [["already-applied", "/base/tree", "example-timeout"]],
                             "workTree": False, "partialTree": False, "firstResultUnchanged": True}, inputs=INPUTS)
def modified_tree(work):
    series = series_of(work)
    replay = stage(work, series, target="first")
    stage(work, reviewed(work, "one.json", keep("example-timeout")), target="one")
    whole = evidence.refusals(lambda: stage(work, series, tree="first", target="again"))
    one = evidence.refusals(lambda: stage(work, series, tree="one", target="again"))
    return {"whole": codes(whole), "afterFirst": codes(one), "firstDifference": whole[0]["related"],
            **left(work, "again"), "firstResultUnchanged": tree_digest(work / "first") == replay.tree}


# --- OSB-087 ----------------------------------------------------------------------

context = evidence.Ticket("OSB-087", "Strict-context comparison",
                          limits=(MADE_UP, "git's own report of a moved hunk is what is read, so the check needs git."))


TWO = keep("example-timeout", "example-early")


@context.reference("Replay two neutral edits whose context is exactly in its place.",
                   expected="The recorded target and resulting bytes match.",
                   require={"target": True, "options": OPTIONS_AFTER}, inputs=INPUTS)
def exact_context(work):
    series = reviewed(work, "two.json", TWO)
    replay = stage(work, series)
    return {"target": replay.tree == series.patches[-1].after == tree_digest(work / "work"), "tree": replay.tree,
            "options": (work / "work" / OPTIONS).read_text()}


@context.contrasting("Shift the context by one line, and have the shifted tree itself approved as the base.",
                     expected="Report the divergence rather than silently accepting approximate application.",
                     require={"otherToolAcceptsIt": True, "refused": [["context-drift", "/patches/1", "example-early"]],
                              "withOldBase": [["rebase-review-required", "/base/tree", "example 1.2"]],
                              "workTree": False, "partialTree": False, "pristineUnchanged": True}, inputs=INPUTS)
def shifted_context(work):
    old = reviewed(work, "two.json", TWO)
    shutil.copytree(work / "kernel-source", work / "shifted")
    (work / "shifted" / OPTIONS).write_text("# One more line.\n" + OPTIONS_BEFORE)
    series = reviewed(work, "shifted.json", TWO, tree="shifted")  # patch(1) takes the moved lines
    return {"otherToolAcceptsIt": series.patches[1].after != series.patches[1].before,
            "refused": codes(evidence.refusals(lambda: stage(work, series, tree="shifted"))),
            "withOldBase": codes(evidence.refusals(lambda: stage(work, old, tree="shifted"))), **left(work)}


# --- OSB-088 ----------------------------------------------------------------------

scope = evidence.Ticket("OSB-088", "Per-patch path delta", limits=(MADE_UP,))


@scope.reference("Apply the reviewed series to its intended files.",
                 expected="Every changed path maps to a specific edit.",
                 require={"changed": {DRIVER: ["example-timeout", "example-early"], OPTIONS: ["example-early"],
                                      GREETING: ["greeting-text"]}, "unexplained": []}, inputs=INPUTS)
def intended_files(work):
    replay = stage(work, series_of(work))
    before, after = tree_files(work / "kernel-source"), tree_files(work / "work")
    changed = {name: [step.id for step in replay.steps if name in step.files]
               for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)}
    return {"changed": changed, "unexplained": [name for name, edits in changed.items() if not edits],
            "delta": {step.id: step.files for step in replay.steps}}


@scope.contrasting("Let the first patch change an unrelated file too, with a digest and a result that agree.",
                   expected="Flag the unreviewed path and withhold promotion.",
                   require={"refused": [{"code": "unreviewed-path", "path": "/patches/0/paths",
                                         "subject": "example-timeout", "related": ["Makefile"]}], **NOTHING},
                   inputs=INPUTS)
def unrelated_file(work):
    with (work / "kernel-patches/example-timeout.patch").open("a") as file:
        file.write("diff --git a/Makefile b/Makefile\n--- a/Makefile\n+++ b/Makefile\n@@ -1,2 +1,2 @@\n VERSION = 1\n"
                   "-PATCHLEVEL = 2\n+PATCHLEVEL = 3\n")
    series = reviewed(work, "wider.json")
    return {"refused": evidence.refusals(lambda: stage(work, series)), **left(work)}


# --- OSB-089 ----------------------------------------------------------------------

empty = evidence.Ticket(
    "OSB-089", "No-op source comparison",
    limits=(MADE_UP, "The workflow check-kernel-records.yml stages the real reviewed source twice with the real empty "
            "series and prints the digests; this record does not hold that run."))


@empty.reference("Stage a reviewed empty queue twice.",
                 expected="Both source inventories equal the pristine baseline.",
                 require={"first": True, "second": True, "steps": 0}, inputs=INPUTS)
def two_stages(work):
    series = reviewed(work, "empty.json", keep())
    pristine = tree_files(work / "kernel-source")
    one, two = stage(work, series, target="first"), stage(work, series, target="second")
    return {"first": tree_files(work / "first") == pristine, "second": tree_files(work / "second") == pristine,
            "steps": len(one.steps) + len(two.steps), "inventory": pristine,
            "trees": [check_staged(one, work / "first"), check_staged(two, work / "second")]}


@empty.contrasting("Change a file and add one in the staged copy, which no patch entry lists.",
                   expected="Identify the drift even though no patch entry exists.",
                   require={"drift": [["source-drift", "/Makefile", "Makefile"],
                                      ["source-drift", "/init~1extra.c", "init/extra.c"]],
                            "pristineUnchanged": True}, inputs=INPUTS)
def unlisted_change(work):
    replay = stage(work, reviewed(work, "empty.json", keep()))
    (work / "work/Makefile").write_text("VERSION = 1\nPATCHLEVEL = 9\n")
    (work / "work/init/extra.c").write_text("/* Not from any patch. */\n")
    refused = evidence.refusals(lambda: check_staged(replay, work / "work"))
    return {"drift": codes(refused), "firstDifference": refused[0]["related"],
            "pristineUnchanged": left(work)["pristineUnchanged"]}


# --- OSB-090 ----------------------------------------------------------------------

configuration = evidence.Ticket(
    "OSB-090", "Resolved option report",
    limits=(MADE_UP, "The made-up tree resolves its options with an awk model of one Kconfig rule. The workflow "
            "check-kernel-records.yml runs the same function with the kernel's own Kconfig; this record does not "
            "hold that run."))
CONFIGURED = (*INPUTS, "tests/evidence/fixtures/kernel-options")


def resolved(work, config: str) -> dict:
    shutil.copytree(work / "kernel-options", work / "kernel-source", dirs_exist_ok=True)
    series = reviewed(work, "configured.json")
    (work / "kernel-patches/example.config").write_text(config)
    stage(work, series)
    return resolve_configuration(series, config.encode(), OVERRIDES, work / "work", work / "output")


@configuration.reference("Generate the effective configuration for the patched tree.",
                         expected="Report the final value of every patch-required option.",
                         require={"options": {"CONFIG_EXAMPLE_EARLY": {
                             "configuration": "n", "effective": "y", "neededBy": ["override", "example-early"]}},
                             "effectiveText": "CONFIG_EXAMPLE=y\nCONFIG_EXAMPLE_EARLY=y\n"}, inputs=CONFIGURED)
def kept_option(work):
    report = resolved(work, "CONFIG_EXAMPLE=y\n# CONFIG_EXAMPLE_EARLY is not set\n")
    return {**report, "effectiveText": (work / "output/.config").read_text()}


@configuration.contrasting("Ask for the option while the one that it depends on is off.",
                           expected="Stop before compilation and name the unresolved requirement.",
                           require={"refused": [["unresolved-option", "/overrides/0", "CONFIG_EXAMPLE_EARLY"],
                                                ["unresolved-option", "/patches/1/configuration/CONFIG_EXAMPLE_EARLY",
                                                 "CONFIG_EXAMPLE_EARLY"]],
                                    "effectiveText": "# CONFIG_EXAMPLE is not set\n",
                                    "outputFiles": [".config"]}, inputs=CONFIGURED)
def discarded_override(work):
    refused = evidence.refusals(lambda: resolved(work, "# CONFIG_EXAMPLE is not set\n"))
    return {"refused": codes(refused), "firstDifference": refused[0]["related"],
            "effectiveText": (work / "output/.config").read_text(),
            "outputFiles": sorted(path.name for path in (work / "output").iterdir())}


# --- OSB-098 ----------------------------------------------------------------------

interruption = evidence.Ticket(
    "OSB-098", "Patch interruption trace",
    limits=(MADE_UP, "The process is killed. A loss of power, which can also lose finished writes, is not tried."))

# Stands before the real git: the first patch goes in, the second leaves half a file and kills the caller.
KILLER = f"""#!/bin/sh
if [ ! -e ../first-patch ]; then
  : >../first-patch
  exec "$REAL_GIT" "$@"
fi
head -c 60 {DRIVER} >half && cat half >{DRIVER} && rm half
kill -9 $PPID
"""
CHILD = """
import sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
import kernel_patch_queue
work = Path(sys.argv[3])
kernel_patch_queue.stage(work, kernel_patch_queue.series_of(work))
"""


@interruption.reference("Restart from the verified pristine copy after a completed replay.",
                        expected="The series yields the same final digest.",
                        require={"same": True, "reviewed": True}, inputs=INPUTS)
def restarted(work):
    series = series_of(work)
    first = stage(work, series, target="first")
    again = stage(work, series, target="second")
    return {"trees": [first.tree, again.tree], "same": tree_digest(work / "first") == tree_digest(work / "second"),
            "reviewed": again.tree == series.patches[-1].after}


@interruption.contrasting("Kill the program while its second patch has changed half a file.",
                          expected="Require a fresh base and do not reuse the dirty tree.",
                          require={"killedBy": 9, "wholeTreeAfterKill": False, "dirtyTreeAfterKill": True,
                                   "halfFile": DRIVER_AFTER[:60],
                                   "nextRun": [["interrupted-work-tree", "/", None]],
                                   "dirtyTreeAsBase": [["rebase-review-required", "/base/tree", "example 1.2"]],
                                   "dirtyTreeUntouched": True, "pristineUnchanged": True, "afterRemoval": True},
                          inputs=INPUTS)
def killed(work):
    series, dirty = series_of(work), work / "work.partial"
    (work / "bin").mkdir()
    (work / "bin/git").write_text(KILLER)
    (work / "bin/git").chmod(0o755)
    run = subprocess.run([sys.executable, "-B", "-c", CHILD, str(evidence.HERE), str(Path(__file__).parent), str(work)],
                         check=False, env=os.environ | {"PATH": f"{work / 'bin'}:{os.environ['PATH']}",
                                                        "REAL_GIT": shutil.which("git")})
    result = {"killedBy": -run.returncode, "wholeTreeAfterKill": (work / "work").exists(),
              "dirtyTreeAfterKill": dirty.exists(), "halfFile": (dirty / DRIVER).read_text()}
    before = tree_digest(dirty)
    result |= {"nextRun": codes(evidence.refusals(lambda: stage(work, series))),
               "dirtyTreeAsBase": codes(evidence.refusals(
                   lambda: stage(work, series, tree="work.partial", target="other"))),
               "dirtyTreeUntouched": tree_digest(dirty) == before,
               "pristineUnchanged": tree_digest(work / "kernel-source") == series.tree}
    shutil.rmtree(dirty)
    return {**result, "afterRemoval": stage(work, series).tree == series.patches[-1].after}


# --- OSB-099 ----------------------------------------------------------------------

upstream = evidence.Ticket(
    "OSB-099", "Upstream equivalence record",
    limits=(MADE_UP, "Equivalent means that the exact change is there, in its place. Whether upstream solved the same "
            "problem in another way is the reviewer's question; the program calls that a conflict."))
ACCEPTED = "accepted in example 1.3, https://upstream.example.invalid/changes/example-timeout"


def next_tree(work: Path, **files: str) -> None:
    """The base "example 1.3": another version, and the given files."""
    shutil.copytree(work / "kernel-source", work / "next")
    (work / "next/Makefile").write_text("VERSION = 1\nPATCHLEVEL = 3\n")
    for name, text in files.items():
        (work / "next" / {"driver": DRIVER, "options": OPTIONS}[name]).write_text(text)


def move(work: Path, decisions: dict):
    """Replay on the old base, compare with the next one, and rebase with the decisions."""
    series = series_of(work)
    edits = compare_upstream(series, work / "kernel-patches", stage(work, series, target="old"), work / "next",
                             work / "comparison")
    return edits, lambda: rebase(series, edits, "example 1.3", tree_digest(work / "next"), decisions)


def decisions(*names: str) -> dict:
    return {name: {"review": f"example-decision/next/{name}", **({"upstream": ACCEPTED} if name == "example-timeout"
                                                                 else {})} for name in names}


ALL = ("example-timeout", "example-early", "greeting-text")


@upstream.reference("Compare the reviewed files, the intended change and a new tree that has the first change.",
                    expected="Retire an equivalent edit only after review.",
                    require={"states": {"example-timeout": "equivalent", "example-early": "required",
                                        "greeting-text": "required"},
                             "timeout": {"before": expected(DRIVER_BEFORE), "after": expected(DRIVER_AFTER),
                                         "candidate": expected(DRIVER_AFTER)},
                             "withoutReview": [["unreviewed-edit", "/patches/0", "example-timeout"]],
                             "retiredAfterReview": ["example-timeout"], "scratchLeft": False}, inputs=INPUTS)
def accepted_upstream(work):
    next_tree(work, driver=DRIVER_AFTER)
    edits, held = move(work, decisions("example-early", "greeting-text"))
    result, _ = rebase(series_of(work), edits, "example 1.3", tree_digest(work / "next"), decisions(*ALL))
    return {"states": {edit.id: edit.state for edit in edits}, "timeout": edits[0].files[DRIVER],
            "withoutReview": codes(evidence.refusals(held)), "retiredAfterReview": [item.id for item in result.retired],
            "record": [asdict(item) for item in result.retired], "edits": [asdict(edit) for edit in edits],
            "scratchLeft": (work / "comparison.partial").exists()}


@upstream.contrasting("Compare a new tree that has only one of the two files of the second change.",
                      expected="Retain a conflict requiring a human decision.",
                      require={"states": {"example-timeout": "required", "example-early": "conflict",
                                          "greeting-text": "required"},
                               "evenWithDecisions": [["upstream-conflict", "/patches/1", "example-early"]]},
                      inputs=INPUTS)
def half_accepted(work):
    next_tree(work, options=OPTIONS_AFTER)
    edits, held = move(work, decisions(*ALL))
    return {"states": {edit.id: edit.state for edit in edits}, "conflict": edits[1].files,
            "evenWithDecisions": codes(evidence.refusals(held))}


# --- OSB-100 ----------------------------------------------------------------------

rebased = evidence.Ticket("OSB-100", "Rebase review bundle", limits=(MADE_UP,))


def moved_series(work: Path):
    """All three patches on a next tree that also gives the option another title."""
    next_tree(work, options=OPTIONS_BEFORE.replace("Example device", "Example board"))
    edits, finish = move(work, decisions(*ALL))
    result, bundle = finish()
    return result, bundle


@rebased.reference("Replay the still-required edits on the new approved tree.",
                   expected="Produce a new series identity and reviewed per-edit differences.",
                   require={"newIdentity": True, "reviews": {name: f"example-decision/next/{name}" for name in ALL},
                            "changedInput": {"example-timeout": [], "example-early": [OPTIONS], "greeting-text": []},
                            "beforeReview": [["unreviewed-series", "/review", None]], "matches": True,
                            "readsBack": True}, inputs=INPUTS)
def retained_edits(work):
    series, bundle = moved_series(work)
    before = evidence.refusals(lambda: stage(work, series, tree="next"))
    approved = replace(series, review="example-decision/series-next")
    (work / "next-series.json").write_bytes(serialize_series(approved))
    replay = stage(work, approved, tree="next")
    author = reviewed(work, "author.json", tree="next")  # patch(1) again, to compare the result with
    return {"newIdentity": approved.identity != series_of(work).identity, "bundle": bundle,
            "reviews": {edit["id"]: edit["decision"]["review"] for edit in bundle["edits"]},
            # Compared with the content that the edit was first reviewed on.
            "changedInput": {edit["id"]: [name for name, row in edit["files"].items()
                                          if row["before"] != row["candidate"]] for edit in bundle["edits"]},
            "beforeReview": codes(before), "matches": replay.tree == author.patches[-1].after,
            "readsBack": decode_series((work / "next-series.json").read_bytes()) == approved}


@rebased.contrasting("Keep the old base digest in one retained entry.",
                     expected="Reject the mixed series before compilation.",
                     require={"refused": [["mixed-series", "/patches/1/before", "example-early"]], **NOTHING},
                     inputs=INPUTS)
def stale_entry(work):
    series, _ = moved_series(work)
    first, early, greeting = series.patches
    mixed = replace(series, review="example-decision/series-next",
                    patches=(first, replace(early, before=series_of(work).patches[1].before), greeting))
    refused = evidence.refusals(lambda: stage(work, mixed, tree="next"))
    return {"refused": codes(refused), "firstDifference": refused[0]["related"], **left(work)}


# --- OSB-101 ----------------------------------------------------------------------

retirement = evidence.Ticket(
    "OSB-101", "Retirement dependency comparison",
    limits=(MADE_UP, "The program checks that the evidence names this base and a decision. It does not follow the "
            "references."))


@retirement.reference("Remove a prerequisite that upstream took over, and record what replaces it in the new base.",
                      expected="The remaining order has explicit justification.",
                      require={"before": {"example-timeout": {}, "greeting-text": {}, "example-early": {
                          "example-timeout": {"from": "series", "position": 0}}},
                          "sources": {"example-early": "base"}, "queue": ["example-early", "greeting-text"],
                          "matches": True}, inputs=INPUTS)
def replaced_prerequisite(work):
    next_tree(work, driver=DRIVER_AFTER)
    _, finish = move(work, decisions(*ALL))
    series = replace(finish()[0], review="example-decision/series-next")
    author = reviewed(work, "author.json", lambda value: value.update(
        patches=[{**patch, "requires": []} for patch in value["patches"][1:]]), tree="next")
    after = dependencies(series)
    return {"before": dependencies(series_of(work)), "after": after,
            "sources": {name: row["from"] for name, needs in after.items() for row in needs.values()},
            "queue": approved_queue(series),
            "matches": stage(work, series, tree="next").tree == author.patches[-1].after}


@retirement.contrasting("Retire the prerequisite without evidence, and with evidence from another base.",
                        expected="Leave dependents blocked rather than deleting the edge.",
                        require={name: {"edge": ["example-timeout"], "missing": ["prerequisite example-timeout"],
                                        "queue": ["greeting-text"], "workTree": False,
                                        "refused": [["patch-not-admitted", "/patches/0", "example-early"]]}
                                 for name in ("noEvidence", "otherBase")}, inputs=INPUTS)
def unproven_prerequisite(work):
    next_tree(work, driver=DRIVER_AFTER)
    _, finish = move(work, decisions(*ALL))
    series, result = replace(finish()[0], review="example-decision/series-next"), {}
    proof, = series.retired
    for name, row in (("noEvidence", replace(proof, tree=None, upstream=None, review=None)),
                      ("otherBase", replace(proof, tree=series_of(work).tree))):
        held = decode_series(canonical_bytes(parse_json(serialize_series(replace(series, retired=(row,))))))
        verdict = next(item for item in assess(held) if item.id == "example-early")
        result[name] = {"edge": held.patches[0].requires, "missing": verdict.missing, "queue": approved_queue(held),
                        "refused": codes(evidence.refusals(lambda: stage(work, held, tree="next"))),
                        "workTree": (work / "work").exists()}
    return result


tickets = (journal, second, context, scope, empty, configuration, interruption, upstream, rebased, retirement)
