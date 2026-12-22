"""BLD-007: only a declared combination of architecture, packages, firmware and loader is planned."""
import evidence
from ferox_image import lock, targets
from ferox_image.targets import Request

ticket = evidence.Ticket(
    "BLD-007", "Target allowlist and the outcomes of a build preview",
    limits=("A dry plan on a made-up lock and profile. Nothing was built or started, and no hardware is supported by "
            "being listed.",
            "The rows are proposed by OSB-009 and OSB-010. Their adoption as release targets is a decision of the F0 "
            "gate."))
INPUTS = ("image/targets.json", "tests/evidence/fixtures/image-target")


def preview(work, *requests: Request) -> dict:
    planned = []
    refused = evidence.refusals(lambda: planned.append(targets.plan(
        targets.decode((work / "targets.json").read_bytes()), requests,
        lock.decode((work / "image-target/inputs.lock.json").read_bytes()), work / "image-target/profile")))
    return {"rows": [row["row"] for plan in planned for row in plan["rows"]], "refused": refused}


@ticket.reference("Preview the profile's own combinations.",
                  expected="Each declared combination proceeds to planning.",
                  require={"rows": ["x86_64-bios", "x86_64-uefi"], "refused": []}, inputs=INPUTS)
def declared_combinations(work):
    return preview(work, *targets.profile_requests(work / "image-target/profile"))


@ticket.contrasting("Keep the target, but take packages for aarch64; then keep the packages and take the UEFI loader "
                    "for BIOS.",
                    expected="Both are stopped as mismatches. No other package layer or loader is used instead.",
                    require={
                        "packages": {"rows": [], "refused": [{"code": "mismatched-packages", "path": "/packages",
                                                              "subject": "aarch64", "related": []}]},
                        "loader": {"rows": [], "refused": [{"code": "mismatched-loader", "path": "/loader",
                                                            "subject": "systemd-boot", "related": ["x86_64-bios"]}]},
                    }, inputs=INPUTS)
def parts_that_do_not_match(work):
    return {"packages": preview(work, Request("x86_64", "aarch64", "bios")),
            "loader": preview(work, Request("x86_64", "x86_64", "bios", "systemd-boot"))}


@ticket.contrasting("Ask for an architecture that is not listed.",
                    expected="It is stopped with an outcome of its own, and the list stays as it is.",
                    require={"rows": [], "refused": [{"code": "unknown-architecture", "path": "/architecture",
                                                      "subject": "riscv64", "related": []}], "policyChanged": False},
                    inputs=INPUTS)
def unlisted_architecture(work):
    before = (work / "targets.json").read_bytes()
    return {**preview(work, Request("riscv64", "riscv64", "uefi")),
            "policyChanged": before != (work / "targets.json").read_bytes()}
