"""Move a patch series to a newer source tree. See docs/architecture/kernel-patches.md.

Programs compare and people decide: nothing here drops or keeps a patch without a named decision, and the series that
comes out has no review yet, so it cannot be applied until somebody gives it one.
"""
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
import shutil

from .documents import Diagnostic, Refusal, pointer, refuse
from .kernel_patches import (Replay, Retired, Series, check_chain, check_files, files_digest, git_apply,
                             partial_tree, tree_files)


@dataclass(frozen=True)
class Edit:
    """One patch on the new tree, where the patches before it are in when they are still needed."""
    id: str
    state: str  # "required": it fits exactly; "equivalent": its whole change is there; "conflict": a person decides
    reason: str
    before: str  # the tree digest it got and the one it leaves; the same when it was not applied
    after: str
    files: Mapping[str, Mapping[str, str]]  # per path the reviewed content before and after it, and the new tree's


def compare_upstream(series: Series, patches: Path, replay: Replay, candidate: Path, work: Path) -> tuple[Edit, ...]:
    """Try each patch on a copy of the new tree, forwards and backwards. The copy is removed again."""
    if replay.series != series.identity:
        raise refuse("unassociated-replay", "/", "this journal belongs to another series",
                     related=(series.identity, replay.series))
    contents = check_files(series, patches)
    scratch = partial_tree(work)
    shutil.copytree(candidate, scratch, symlinks=True)
    try:
        files, edits = tree_files(scratch), []
        for step in replay.steps:
            forward, why_not = git_apply(scratch, contents[step.id], "--check")
            backward, _ = git_apply(scratch, contents[step.id], "--check", "--reverse")
            seen = {name: {**row, "candidate": " ".join(files.get(name, ("absent",)))}
                    for name, row in step.files.items()}
            before = files_digest(files)
            if (forward, backward) == ("exact", "refused"):
                git_apply(scratch, contents[step.id])
                files = tree_files(scratch)
                state, reason = "required", "the new tree does not have the change, and the patch fits exactly"
            elif (forward, backward) == ("refused", "exact"):
                state, reason = "equivalent", "the new tree has the whole change in its place"
            elif "moved" in (forward, backward):
                state, reason = "conflict", "the lines around the change are at another place"
            else:
                state, reason = "conflict", f"the new tree has neither the old lines nor the whole change: {why_not}"
            edits.append(Edit(step.id, state, reason, before, files_digest(files), seen))
    finally:
        shutil.rmtree(scratch)
    return tuple(edits)


def rebase(series: Series, edits: tuple[Edit, ...], label: str, base: str,
           decisions: Mapping[str, Mapping[str, str]]) -> tuple[Series, dict]:
    """Make the series for the new tree from the comparison and one decision per patch, and say what differs.

    A decision has a "review", and for a patch that upstream has, the "upstream" change that replaced it.
    """
    found, retained, retired = [], [], list(series.retired)
    check_chain(series)
    if [edit.id for edit in edits] != [patch.id for patch in series.patches]:
        raise refuse("unassociated-comparison", "/patches", "the comparison is not about these patches")
    for number, (patch, edit) in enumerate(zip(series.patches, edits)):
        decision = decisions.get(patch.id, {})
        if edit.state == "conflict":
            found.append(Diagnostic("upstream-conflict", pointer("patches", number), f"a person has to decide: "
                                    f"{edit.reason}", subject=patch.id, related=tuple(edit.files)))
        elif not decision.get("review") or edit.state == "equivalent" and not decision.get("upstream"):
            found.append(Diagnostic("unreviewed-edit", pointer("patches", number), f"it is {edit.state} on the new "
                                    "tree, and nobody has confirmed that", subject=patch.id))
        elif edit.state == "equivalent":
            retired.append(Retired(patch.id, patch.digest, base, decision["upstream"], decision["review"]))
        else:
            retained.append(replace(patch, before=edit.before, after=edit.after,
                                    admission={**patch.admission, "review": decision["review"]}))
    if found:
        raise Refusal(found)
    # A patch that an earlier rebase retired was not compared with this tree. Its old evidence no longer counts, and
    # what requires it stays held until somebody finds the change here too.
    result = Series(label, base, None, tuple(retained), tuple(retired))
    check_chain(result)
    return result, {
        "from": {"label": series.label, "tree": series.tree, "series": series.identity},
        "to": {"label": label, "tree": base, "series": result.identity},
        "edits": [{**asdict(edit), "decision": dict(decisions[edit.id]),
                   "reviewedBefore": patch.before, "reviewedAfter": patch.after}
                  for patch, edit in zip(series.patches, edits)]}
