"""OSB-073: every difference from upstream's default configuration has a consumer or an exclusion."""
from collections import Counter

import evidence
from ferox_image.kernel import (Override, bound_configuration, decode_baseline, decode_review, explain,
                                explain_overrides, read_differences, read_options)

ticket = evidence.Ticket(
    "OSB-073", "Configuration rationale table",
    limits=("Upstream's default is x86_64_defconfig of the same source tree, made by the workflow "
            "check-kernel-records.yml with the tools of the pinned snapshot.",
            "Most exclusions cover a directory of the kernel source with one reason. They say that Ferox makes no "
            "claim about those options, not that each was studied.",
            "Ferox has no local override; the one in the contrasting case is made up."))
INPUTS = tuple(f"image/kernel/{name}" for name in
               ("baseline.json", "config.x86_64", "config-differences.txt", "review.json"))


def read(work):
    return (decode_baseline((work / "baseline.json").read_bytes()), decode_review((work / "review.json").read_bytes()),
            (work / "config.x86_64").read_bytes())


@ticket.reference("Compare the reviewed configuration with the upstream default.",
                  expected="Every difference names a consumer or an intentional exclusion.",
                  require={"differences": 8381, "withoutReason": 0, "asInConfiguration": True}, inputs=INPUTS)
def reviewed_configuration(work):
    baseline, review, data = read(work)
    options = bound_configuration(baseline, data)
    differences = read_differences((work / "config-differences.txt").read_bytes())
    reasons = explain(differences, review)
    (work / "reasons.tsv").write_text("".join(
        "\t".join((row.option, row.default, row.effective, row.kind, "; ".join(row.names))) + "\n"
        for row in reasons), encoding="utf-8")
    return {"differences": len(reasons), "withoutReason": sum(not row.names for row in reasons),
            "asInConfiguration": all(options.get(row.option, "n") == row.effective for row in reasons),
            "consumers": {row.option: row.names for row in reasons if row.kind == "consumer"},
            "exclusions": Counter(row.names[0] for row in reasons if row.kind == "exclusion")}


@ticket.contrasting("Turn on one Btrfs debug option without a reason.",
                    expected="Keep the baseline under review with a focused difference.",
                    require={"stillTheReviewedKernel": False,
                             "refused": [{"code": "unexplained-difference", "path": "/overrides",
                                          "subject": "CONFIG_BTRFS_DEBUG", "related": []}],
                             "withAnEntry": [["CONFIG_BTRFS_DEBUG", "n", "y", "consumer", ["installed-root"]]]},
                    inputs=INPUTS)
def unexplained_override(work):
    baseline, review, data = read(work)
    proposed = data.replace(b"# CONFIG_BTRFS_DEBUG is not set", b"CONFIG_BTRFS_DEBUG=y")
    (work / "proposed.config").write_bytes(proposed)
    before, after = read_options(data), read_options(proposed)
    entry = Override("CONFIG_BTRFS_DEBUG", "y", "installed-root", None)
    return {"stillTheReviewedKernel": not evidence.refusals(lambda: bound_configuration(baseline, proposed)),
            "refused": evidence.refusals(lambda: explain_overrides(before, after, review.overrides)),
            "withAnEntry": [[row.option, row.default, row.effective, row.kind, row.names]
                            for row in explain_overrides(before, after, (entry,))]}
