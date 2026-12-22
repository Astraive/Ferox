"""OSB-081: a series is used only on the exact source tree it was reviewed against."""
import evidence
from ferox_image.kernel import read_options
from ferox_image.kernel_patches import apply_series, check_base, decode_series, tree_digest

ticket = evidence.Ticket(
    "OSB-081", "Pre-application identity check",
    limits=("The source tree and patches are made up and small. The digest of the real kernel tree is in "
            "image/kernel/baseline.json; the workflow check-kernel-records.yml made it with the same function.",))
INPUTS = ("tests/evidence/fixtures/kernel-source", "tests/evidence/fixtures/kernel-patches")


@ticket.reference("Compare the reviewed digest with the pristine tree.",
                  expected="The base identity matches before the first edit.",
                  require={"matches": True, "workTree": False}, inputs=INPUTS)
def reviewed_tree(work):
    series = decode_series((work / "kernel-patches/series.json").read_bytes())
    digest = check_base(series, work / "kernel-source")
    return {"reviewed": series.tree, "pristine": digest, "matches": series.tree == digest,
            "workTree": (work / "work").exists()}


@ticket.contrasting("Use another tree with the same version label.",
                    expected="Hold application for rebase review.",
                    require={"sameLabel": True, "codes": ["rebase-review-required"], "workTree": False,
                             "treeUnchanged": True}, inputs=INPUTS)
def replaced_tree(work):
    series = decode_series((work / "kernel-patches/series.json").read_bytes())
    tree = work / "kernel-source"
    label = (tree / "Makefile").read_text()
    file = tree / "drivers/example/example.c"
    file.write_text(file.read_text().replace("made-up driver", "replaced driver"))
    before = tree_digest(tree)
    options = read_options(b"CONFIG_EXAMPLE=y\nCONFIG_EXAMPLE_EARLY=y\n")
    refused = evidence.refusals(lambda: apply_series(series, work / "kernel-patches", tree, work / "work", options))
    return {"sameLabel": (tree / "Makefile").read_text() == label, "label": series.label,
            "codes": [item["code"] for item in refused], "refused": refused, "workTree": (work / "work").exists(),
            "treeUnchanged": tree_digest(tree) == before}
