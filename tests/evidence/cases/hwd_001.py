"""HWD-001: which targets are admitted, which are proposed, and what a missing one says."""
from pathlib import Path
import evidence
from ferox_image import admission
from target_fixture import LIMIT, TABLE, asked, table

ticket = evidence.Ticket("HWD-001", "Compatibility and access matrix", limits=(LIMIT,))
RECEIPTS = tuple(f"tests/boot/observed/boot-{name}-receipts.json" for name in ("bios", "uefi"))
INSTALLED = "tests/installer/observed/install-bios-receipts.json"


BIOS, UEFI = "x86_64-qemu-bios-kvm-optical", "x86_64-qemu-uefi-kvm-optical"


@ticket.reference("Read the table, and judge the receipts of one image's start on the two admitted guests.",
                  expected="Guests, computers and a cloud are listed with an owner each. A receipt counts for its own guest, and no target is supported.",
                  require={"rows": {"admitted": ["vm"], "proposed": ["cloud", "physical", "vm"], "excluded": ["physical"]}, "withoutEvidenceOwner": [],
                           "receipts": {BIOS: "Pass", UEFI: "Pass"}, "supported": False}, inputs=(TABLE, *RECEIPTS))
def matrix(work):
    known = table(work)
    rows = {}
    for entry in known["targets"].values():
        rows.setdefault(entry["status"], set()).add(entry["modality"])
    seen = {target: evidence.parse_json((work / Path(name).name).read_bytes())[0] for target, name in zip((BIOS, UEFI), RECEIPTS)}
    return {"rows": {status: sorted(found) for status, found in rows.items()},
            "withoutEvidenceOwner": [name for name, entry in known["targets"].items() if not entry["evidenceOwner"]],
            "receipts": {target: asked(known, target, "live-console", one) for target, one in seen.items()},
            "supported": any(admission.verdict(known, target, "live-console", one)["supported"] for target, one in seen.items())}


@ticket.contrasting("Withhold one receipt, use the other firmware's instead, offer the installation on the proposed guest with disks to the admitted one, and ask for a computer, an encrypted root, Secure Boot and a speech review.",
                    expected="A missing receipt is Not run, a wrong one is refused, and nothing that the owner hasn't admitted gets a verdict.",
                    require={"withheld": "Not run", "otherFirmware": "other-target, other-machine", "guestWithDisks": "other-target", "computer": "not-admitted", "encryptedRoot": "not-admitted",
                             "secureBoot": "not-admitted", "combined": "not-admitted", "speech": "not-admitted", "driversInAGuest": "not-covered"},
                    inputs=(TABLE, RECEIPTS[0], INSTALLED))
def gaps(work):
    known = table(work)
    bios = evidence.parse_json((work / Path(RECEIPTS[0]).name).read_bytes())[0]
    installed = next(one for one in evidence.parse_json((work / Path(INSTALLED).name).read_bytes()) if one["criterionId"] == "INSTALL-VM")
    return {"withheld": asked(known, BIOS, "live-console"), "otherFirmware": asked(known, UEFI, "live-console", bios),
            "guestWithDisks": asked(known, BIOS, "install", installed),
            "computer": asked(known, "workstation-1", "device-start"), "encryptedRoot": asked(known, "guest-luks2-root", "install"),
            "secureBoot": asked(known, "guest-uefi-secure-boot", "live-console"), "combined": asked(known, "guest-combined", "install"),
            "speech": asked(known, "workstation-1", "accessible-console"), "driversInAGuest": asked(known, BIOS, "physical-drivers", bios)}
