"""OSB-032: a computer without the test firmware does not change what is in scope."""
import evidence
from ferox_image import targets

ticket = evidence.Ticket(
    "OSB-032", "Target availability diagnostic",
    limits=("The firmware files here are placeholders. No virtual machine was started.",
            "Which files count as a fixture is the list that tests/boot/serial_vm.py uses. A test compares the two."))
POLICY = "image/targets.json"
UEFI = targets.Request("x86_64", "x86_64", "uefi")


def lab(work):
    """A computer with one firmware set for UEFI."""
    for name in ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"):
        path = work / "lab/usr/share/OVMF" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"placeholder for {name}\n")
    return targets.decode((work / "targets.json").read_bytes())


@ticket.reference("Resolve the UEFI row on a computer that has its firmware set.",
                  expected="Each file of the set is recorded with its digest.",
                  require={"available": True, "decision": "included", "row": "x86_64-uefi", "files": {
                      "code": {"path": "usr/share/OVMF/OVMF_CODE_4M.fd", "digest":
                               "sha256:a65647f64852fb9f563a08859de33d116f9ee405cdf35392f0a8014226ab6437"},
                      "variables": {"path": "usr/share/OVMF/OVMF_VARS_4M.fd", "digest":
                                    "sha256:9ec458a409ec8601f0874c657d92a1e911509ff241dd5b3cb3105630c4e10d9c"}}},
                  inputs=(POLICY,))
def firmware_is_there(work):
    policy = lab(work)
    return targets.firmware_fixture(targets.select(policy, UEFI), work / "lab")


@ticket.contrasting("Take away one file of the set and leave the policy as it is.",
                    expected="The row is unavailable on this computer. It is still in scope, unlike an excluded row.",
                    require={"fixture": "fixture-unavailable", "decision": "included", "excludedRow": "out-of-scope",
                             "policyChanged": False},
                    inputs=(POLICY,))
def firmware_is_missing(work):
    policy = lab(work)
    (work / "lab/usr/share/OVMF/OVMF_VARS_4M.fd").unlink()
    row = targets.select(policy, UEFI)
    fixture, = evidence.refusals(lambda: targets.firmware_fixture(row, work / "lab"))
    excluded, = evidence.refusals(lambda: targets.select(policy, targets.Request("x86_64", "x86_64",
                                                                                 "uefi-secure-boot")))
    return {"fixture": fixture["code"], "searched": fixture["related"], "decision": row.decision.status,
            "excludedRow": excluded["code"],
            "policyChanged": targets.decode((work / "targets.json").read_bytes()).identity != policy.identity}
