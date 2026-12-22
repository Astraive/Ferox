"""OSB-071: the kernel is traced to its sources; a release label alone is not."""
import evidence
from ferox_image.kernel import decode_baseline, locked_kernel
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-071", "Kernel lineage record",
    limits=("The record was observed by the workflow check-kernel-records.yml, which makes it again and compares. "
            "This case reads the result; it downloads nothing.",
            "The binary was not rebuilt from the sources. Arch's signature and build record connect the two."))
BASELINE, LOCK = "image/kernel/baseline.json", "image/inputs.lock.json"


@ticket.reference("Trace the kernel package in the input lock to its recipe and sources.",
                  expected="Record source revision, origin and review method.",
                  require={"locked": "image:core/linux 7.3.8.arch1-1",
                           "recipe": "git-sha1:3c3f38b334fefd8672a745012aa86a31d6167a27",
                           "revisions": {"upstream-release": "git-sha1:5c986616994475d0e5f56f22dfddd2fadcd2c07b",
                                         "arch-patch": "git-sha1:2eb56d2900bf514f44946ccc8dbf5179fce94fee"},
                           "procedure": ".github/workflows/check-kernel-records.yml"}, inputs=(BASELINE, LOCK))
def traced_package(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    package = locked_kernel(baseline, decode((work / "inputs.lock.json").read_bytes()))
    return {"locked": f"{package.key} {package.version}", "package": package.digest, "identity": baseline.identity,
            "recipe": baseline.recipe.revision,
            "revisions": {source.role: source.revision for source in baseline.sources},
            "origins": {source.role: [source.locator, source.digest, source.repository, source.key]
                        for source in baseline.sources},
            "method": baseline.review.method, "procedure": baseline.review.procedure}


@ticket.contrasting("Provide only the release label of the same kernel.",
                    expected="Flag unresolved provenance before baseline approval.",
                    require={"unresolved": ["/package", "/recipe", "/sources", "/tree", "/configuration", "/review"]},
                    inputs=(BASELINE,))
def only_a_label(work):
    def strip(value):
        for key in value.keys() - {"kind", "schemaVersion", "build"}:
            del value[key]
        value["build"] = {"release": value["build"]["release"]}

    data = evidence.changed(work / "baseline.json", "label.json", strip)
    return {"unresolved": [item["path"] for item in evidence.refusals(lambda: decode_baseline(data))
                           if item["code"] == "unresolved-provenance"]}
