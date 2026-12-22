"""OSB-079: "no change" is a decision that somebody made, not a missing file."""
import evidence
from ferox_image.kernel import decode_baseline
from ferox_image.kernel_patches import decode_series, no_change

ticket = evidence.Ticket(
    "OSB-079", "Empty-series contract",
    limits=("The empty series is about Ferox's own changes. Arch's patch to the upstream release is part of the "
            "reviewed source and is listed in the baseline.",))
INPUTS = ("image/kernel/baseline.json", "image/kernel/patch-series.json")


@ticket.reference("Resolve the stock kernel with its reviewed empty series.",
                  expected="Emit a traceable no-change decision.",
                  require={"decision": "no-change", "patches": 0,
                           "review": "docs/architecture/kernel-patches.md#the-current-series"}, inputs=INPUTS)
def reviewed_empty_series(work):
    series = decode_series((work / "patch-series.json").read_bytes())
    return {**no_change(series, decode_baseline((work / "baseline.json").read_bytes())), "base": series.tree,
            "patches": len(series.patches)}


@ticket.contrasting("Remove the declaration, its list or its review.",
                    expected="Do not confuse missing review with an empty queue.",
                    require={"noFile": ["missing-series"], "noList": ["missing-field"],
                             "noReview": ["unreviewed-series"]}, inputs=INPUTS)
def nothing_declared(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    data = {"noList": evidence.changed(work / "patch-series.json", "no-list.json", lambda value: value.pop("patches")),
            "noReview": evidence.changed(work / "patch-series.json", "no-review.json",
                                         lambda value: value.pop("review")), "noFile": None}
    return {name: [item["code"] for item in evidence.refusals(lambda: no_change(decode_series(content), baseline))]
            for name, content in data.items()}
