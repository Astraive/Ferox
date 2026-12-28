"""OSB-248: a change voids the claims that depend on it, and no others."""
import copy

import evidence
from ferox_image import candidate

ticket = evidence.Ticket(
    "OSB-248", "Invalidation dependency table",
    limits=("Made-up build receipts, and copies of one real test receipt with other names. scripts/check-evidence.py --earlier makes the same table "
            "for a real image.",
            "Every claim about an image depends on all of its bytes. No claim is kept because only an unrelated part changed: which part a start "
            "reads is not proven by its name."))
RECEIPT, PAIR = "tests/evidence/fixtures/image-receipt.json", "tests/evidence/fixtures/build-pair.json"
KERNEL, ROOT = "/ferox/boot/x86_64/vmlinuz-linux", "/ferox/x86_64/airootfs.sfs"
CLAIMS = ("IMG-003/reviewed-root", "BOOT-KVM/serial")


def given(work) -> tuple:
    """Two builds of one image from two commits, and two claims about the first."""
    claim = evidence.parse_json((work / "image-receipt.json").read_bytes())
    before, after = (evidence.parse_json((work / "build-pair.json").read_bytes())[name] for name in ("first", "second"))
    for build, revision in ((before, claim["source"]["revision"]), (after, "1" * 40)):
        build["source"] = {"revision": revision, "modified": False}
        build["image"]["sha256"] = claim["subject"]["sha256"]
        build["medium"] = {"payload": {KERNEL: "sha256:" + "c" * 64, ROOT: "sha256:" + "d" * 64}}
    claims = []
    for number, name in enumerate(CLAIMS):
        claims.append((name, copy.deepcopy(claim) | {"criterionId": name}))
        claims[-1][1]["procedure"] = {"id": f"procedure {number}", "revision": str(number) * 64}
    return before, after, claims, {f"procedure {number}": str(number) * 64 for number in range(len(CLAIMS))}


def table(before, after, claims, procedures) -> dict:
    report = candidate.invalidated(candidate.candidate_of(after, procedures, [before]), claims, before, after)
    return {"changedParts": report["changedParts"], "claims": {row["claim"]: [row["status"], row["because"]] for row in report["claims"]},
            "repeat": report["repeat"], "dependsOn": {row["claim"]: row["dependsOn"] for row in report["claims"]}}


@ticket.reference("Build the same image again from a commit that corrected only text.",
                  expected="Preserve evidence whose inputs are demonstrably unchanged.",
                  require={"changedParts": [], "claims": {name: ["kept", []] for name in CLAIMS}, "repeat": []}, inputs=(RECEIPT, PAIR))
def corrected_text(work):
    return table(*given(work))


@ticket.contrasting("Change the kernel of the second build. In another table change one procedure, and in a last one build the same bytes with another "
                    "tool.",
                    expected="List each affected claim requiring a fresh result.",
                    require={"kernel": {"changedParts": [KERNEL], "repeat": list(CLAIMS)}, "procedure": {"changedParts": [], "repeat": [CLAIMS[1]]},
                             "tool": {"changedParts": [], "repeat": list(CLAIMS)},
                             "why": [["other-image", "other-revision"], ["other-procedure"], ["other-revision"]]}, inputs=(RECEIPT, PAIR))
def kernel_or_procedure(work):
    before, after, claims, procedures = given(work)
    after["medium"]["payload"][KERNEL] = "sha256:" + "e" * 64
    after["image"]["sha256"] = "f" * 64
    kernel = table(before, after, claims, procedures)
    procedure = table(*given(work)[:3], procedures | {"procedure 1": "9" * 64})
    before, after, claims, procedures = given(work)
    after["tools"]["buildRoot"]["mkarchiso"] = "archiso of another revision"
    tool = table(before, after, claims, procedures)
    return {**{name: {key: report[key] for key in ("changedParts", "repeat")}
               for name, report in (("kernel", kernel), ("procedure", procedure), ("tool", tool))},
            "why": [report["claims"][CLAIMS[1]][1] for report in (kernel, procedure, tool)]}
