"""OSB-074: the same version text does not make two kernels the same."""
import evidence
from ferox_image.kernel import compare, decode_baseline

ticket = evidence.Ticket(
    "OSB-074", "Release identity comparison",
    limits=("The local derivative and the local rebuild are made up: copies of the baseline with other digests. "
            "Ferox builds no kernel.",))
BASELINE = "image/kernel/baseline.json"
OTHER = "sha256:" + "1" * 64


def candidate(work, name: str, derived: bool, *changes: str):
    reviewed = decode_baseline((work / "baseline.json").read_bytes())

    def edit(value):
        value["package"]["digest"] = value["build"]["kernel"] = OTHER
        for key in changes:
            value[key] = OTHER
        if derived:
            value["derivedFrom"] = reviewed.identity

    return reviewed, decode_baseline(evidence.changed(work / "baseline.json", name, edit))


@ticket.reference("Compare the reviewed kernel with a local derivative and a local rebuild of the same version.",
                  expected="Distinguish content and build identities even when display versions match.",
                  require={"patched": {"sameVersionText": True, "sameContent": False, "sameBuild": False,
                                       "relation": "derivative-needs-its-own-review"},
                           "rebuilt": {"sameVersionText": True, "sameContent": True, "sameBuild": False,
                                       "relation": "derivative-needs-its-own-review"}}, inputs=(BASELINE,))
def same_version(work):
    reviewed, patched = candidate(work, "patched.json", True, "tree")
    _, rebuilt = candidate(work, "rebuilt.json", True)
    return {"patched": compare(reviewed, patched), "rebuilt": compare(reviewed, rebuilt),
            "versionText": reviewed.package.version,
            "identities": {"reviewed": [reviewed.content, reviewed.identity],
                           "patched": [patched.content, patched.identity],
                           "rebuilt": [rebuilt.content, rebuilt.identity]}}


@ticket.contrasting("Remove the reference from the derivative to the baseline.",
                    expected="Prevent substitution for the reviewed upstream baseline.",
                    require={"codes": ["missing-derivation"]}, inputs=(BASELINE,))
def missing_reference(work):
    reviewed, patched = candidate(work, "unrelated.json", False, "tree")
    refused = evidence.refusals(lambda: compare(reviewed, patched))
    return {"codes": [item["code"] for item in refused], "refused": refused}
