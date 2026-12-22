"""OSB-031: a firmware row is planned with its own loader only, or not at all."""
import evidence
from ferox_image import lock, targets

ticket = evidence.Ticket(
    "OSB-031", "Firmware planning trace",
    limits=("A dry plan. No loader was installed or started.",
            "The exclusion of Secure Boot is the scope of the first image, not a judgment about later ones."))
POLICY = "image/targets.json"
FIXTURE = "tests/evidence/fixtures/image-target"


def preview(work, *firmware: str) -> dict:
    planned = []
    refused = evidence.refusals(lambda: planned.append(targets.plan(
        targets.decode((work / "targets.json").read_bytes()),
        tuple(targets.Request("x86_64", "x86_64", name) for name in firmware),
        lock.decode((work / "image-target/inputs.lock.json").read_bytes()), work / "image-target/profile")))
    rows = [row for plan in planned for row in plan["rows"]]
    return {"packages": [key for row in rows for key in row["packages"]],
            "files": [name for row in rows for name in row["files"]], "refused": refused, "plans": planned}


@ticket.reference("Plan the BIOS row alone.",
                  expected="Only the BIOS loader's package and file are requested.",
                  require={"packages": ["image:core/syslinux"], "files": ["syslinux/syslinux.cfg"], "refused": []},
                  inputs=(POLICY, FIXTURE))
def one_included_row(work):
    return preview(work, "bios")


@ticket.contrasting("Ask for the BIOS row together with UEFI Secure Boot, which is recorded as excluded.",
                    expected="The recorded decision is returned, and there is no plan, also not for the BIOS row.",
                    require={"plans": [], "refused": [{"code": "out-of-scope", "path": "/firmware",
                                                       "subject": "x86_64-uefi-secure-boot",
                                                       "related": ["docs/guides/build-and-boot-the-first-image.md"]}]},
                    inputs=(POLICY, FIXTURE))
def excluded_row(work):
    return preview(work, "bios", "uefi-secure-boot")
