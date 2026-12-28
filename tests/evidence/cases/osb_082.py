"""OSB-082: all patch files are checked before the first source file changes."""
import evidence
from ferox_image.documents import sha256
from ferox_image.kernel import Override, read_options
from ferox_image.kernel_patches import apply_series, check_files, decode_series, tree_digest

ticket = evidence.Ticket(
    "OSB-082", "Series integrity report",
    limits=("The source tree and patches are made up, and nothing is compiled.",
            "The digests bind the patch files to the series. Who wrote a patch is in its provenance entry."))
INPUTS = ("tests/evidence/fixtures/kernel-source", "tests/evidence/fixtures/kernel-patches")


def apply(work) -> str:
    folder = work / "kernel-patches"
    return apply_series(decode_series((folder / "series.json").read_bytes()), folder, work / "kernel-source",
                        work / "work", read_options((folder / "example.config").read_bytes()),
                        (Override("CONFIG_EXAMPLE_EARLY", "y", "example-early", None),)).tree


@ticket.reference("Read the whole series in its declared order, then apply it to a copy.",
                  expected="Match all patch hashes before staging any modifications.",
                  require={"matched": ["example-timeout", "example-early", "greeting-text"],
                           "workTreeWhenMatched": False, "pristineUnchanged": True, "workTreeChanged": True},
                  inputs=INPUTS)
def complete_series(work):
    series = decode_series((work / "kernel-patches/series.json").read_bytes())
    contents = check_files(series, work / "kernel-patches")
    early = (work / "work").exists()
    result = apply(work)
    return {"matched": list(contents), "digests": {name: sha256(data) for name, data in contents.items()},
            "workTreeWhenMatched": early, "pristineUnchanged": tree_digest(work / "kernel-source") == series.tree,
            "workTreeChanged": result != series.tree, "result": result}


@ticket.contrasting("Replace the last patch file with another revision.",
                    expected="Stop before modifying the first source file.",
                    require={"codes": ["digest-mismatch"], "paths": ["/patches/2/digest"], "workTree": False,
                             "pristineUnchanged": True}, inputs=INPUTS)
def replaced_last_file(work):
    series = decode_series((work / "kernel-patches/series.json").read_bytes())
    last = work / "kernel-patches/greeting-text.patch"
    last.write_text(last.read_text().replace("changed example kernel", "another example kernel"))
    refused = evidence.refusals(lambda: apply(work))
    return {"codes": [item["code"] for item in refused], "paths": [item["path"] for item in refused],
            "refused": refused, "workTree": (work / "work").exists(),
            "pristineUnchanged": tree_digest(work / "kernel-source") == series.tree}
